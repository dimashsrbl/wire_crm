"""PR workflow v2: approx prices, attachment steps, rebuilt approval route."""

from __future__ import annotations

import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text
from sqlalchemy.dialects import postgresql

revision = "0011_pr_workflow_v2"
down_revision = "0010_staff_positions"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "purchase_requisition_lines" in _tables():
        cols = _columns("purchase_requisition_lines")
        if "price_from" not in cols:
            op.add_column(
                "purchase_requisition_lines",
                sa.Column("price_from", sa.String(length=64), nullable=False, server_default=""),
            )
        if "price_to" not in cols:
            op.add_column(
                "purchase_requisition_lines",
                sa.Column("price_to", sa.String(length=64), nullable=False, server_default=""),
            )

    if "approval_route_steps" in _tables():
        cols = _columns("approval_route_steps")
        if "requires_attachment" not in cols:
            op.add_column(
                "approval_route_steps",
                sa.Column("requires_attachment", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            )

    if "approval_tasks" in _tables():
        cols = _columns("approval_tasks")
        if "attachment_path" not in cols:
            op.add_column("approval_tasks", sa.Column("attachment_path", sa.String(length=512), nullable=True))
        if "attachment_name" not in cols:
            op.add_column("approval_tasks", sa.Column("attachment_name", sa.String(length=256), nullable=True))

    bind = op.get_bind()
    tpl = bind.execute(
        text("SELECT id FROM approval_route_templates WHERE document_type = 'pr' LIMIT 1")
    ).first()
    if not tpl:
        return
    template_id = tpl[0]

    positions = {
        row.code: row.id
        for row in bind.execute(text("SELECT id, code FROM job_positions")).mappings()
    }

    # Deactivate old steps; insert the new chain (idempotent by step_key upsert).
    bind.execute(
        text("UPDATE approval_route_steps SET is_active = false WHERE template_id = :tid"),
        {"tid": template_id},
    )

    new_steps = [
        (10, 10, "originator", "Инициатор", "creator", None, "B19", "F19", "G19", False, False),
        (20, 20, "direct_manager", "Непосредственный руководитель", "direct_manager", None, "B22", "F22", "G22", False, False),
        (30, 30, "process_engineer", "Директор технологов / Инженер-технолог", "position", "process_engineer", "B25", "F25", "G25", False, False),
        (30, 30, "project_manager", "Проектный менеджер", "position", "project_manager", "B26", "F26", "G26", False, False),
        (40, 40, "technical_director", "Технический директор", "position", "technical_director", "B29", "F29", "G29", False, False),
        (50, 50, "initiator_ceo_scan", "Печать у гендира и загрузка скана", "creator", None, "B31", "F31", "G31", False, True),
        (60, 60, "procurement", "Закупщик: КП", "manual", "procurement", "B33", "F33", "G33", False, True),
        (70, 70, "initiator_kp", "Инициатор: согласование КП", "creator", None, None, None, None, False, False),
    ]

    for sort_order, parallel_group, key, title, mode, pos_code, name_cell, date_cell, dec_cell, stamp, needs_file in new_steps:
        existing = bind.execute(
            text(
                "SELECT id FROM approval_route_steps WHERE template_id = :tid AND step_key = :key LIMIT 1"
            ),
            {"tid": template_id, "key": key},
        ).first()
        pos_id = positions.get(pos_code) if pos_code else None
        if existing:
            bind.execute(
                text(
                    """
                    UPDATE approval_route_steps SET
                      title = :title,
                      sort_order = :sort_order,
                      parallel_group = :parallel_group,
                      assignee_mode = :mode,
                      position_id = :pos_id,
                      excel_name_cell = :name_cell,
                      excel_date_cell = :date_cell,
                      excel_decision_cell = :dec_cell,
                      requires_stamp = :stamp,
                      requires_attachment = :needs_file,
                      is_active = true
                    WHERE id = :id
                    """
                ),
                {
                    "id": existing[0],
                    "title": title,
                    "sort_order": sort_order,
                    "parallel_group": parallel_group,
                    "mode": mode,
                    "pos_id": pos_id,
                    "name_cell": name_cell,
                    "date_cell": date_cell,
                    "dec_cell": dec_cell,
                    "stamp": stamp,
                    "needs_file": needs_file,
                },
            )
        else:
            bind.execute(
                text(
                    """
                    INSERT INTO approval_route_steps (
                      id, template_id, step_key, title, sort_order, parallel_group,
                      assignee_mode, position_id, excel_name_cell, excel_date_cell,
                      excel_decision_cell, requires_stamp, requires_attachment, is_active
                    ) VALUES (
                      :id, :tid, :key, :title, :sort_order, :parallel_group,
                      :mode, :pos_id, :name_cell, :date_cell, :dec_cell, :stamp, :needs_file, true
                    )
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "tid": template_id,
                    "key": key,
                    "title": title,
                    "sort_order": sort_order,
                    "parallel_group": parallel_group,
                    "mode": mode,
                    "pos_id": pos_id,
                    "name_cell": name_cell,
                    "date_cell": date_cell,
                    "dec_cell": dec_cell,
                    "stamp": stamp,
                    "needs_file": needs_file,
                },
            )

    # Keep finance position holder for Excel-only FIO; ensure inactive finance step stays inactive.
    bind.execute(
        text(
            """
            UPDATE approval_route_steps
            SET is_active = false, requires_stamp = false
            WHERE template_id = :tid AND step_key IN ('finance', 'ceo')
            """
        ),
        {"tid": template_id},
    )


def downgrade() -> None:
    if "approval_tasks" in _tables():
        cols = _columns("approval_tasks")
        if "attachment_name" in cols:
            op.drop_column("approval_tasks", "attachment_name")
        if "attachment_path" in cols:
            op.drop_column("approval_tasks", "attachment_path")
    if "approval_route_steps" in _tables() and "requires_attachment" in _columns("approval_route_steps"):
        op.drop_column("approval_route_steps", "requires_attachment")
    if "purchase_requisition_lines" in _tables():
        cols = _columns("purchase_requisition_lines")
        if "price_to" in cols:
            op.drop_column("purchase_requisition_lines", "price_to")
        if "price_from" in cols:
            op.drop_column("purchase_requisition_lines", "price_from")
