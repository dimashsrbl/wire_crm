"""Rework register table + import + CRM number alignment to R-00035+.

Revision ID: 0054_rw_register
Revises: 0053_pr_priority
Create Date: 2026-08-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0054_rw_register"
down_revision = "0053_pr_priority"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rework_number_seq",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "rework_register_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(length=16), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("product_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("drawing_no", sa.Text(), nullable=False, server_default=""),
        sa.Column("rev", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("batch_serial", sa.Text(), nullable=False, server_default=""),
        sa.Column("ncr_no", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("ecp_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("defect_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("works_done", sa.Text(), nullable=False, server_default=""),
        sa.Column("executor_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("controller_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("register_status", sa.String(length=64), nullable=True),
        sa.Column("site_code", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("rework_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("from_import", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["rework_id"], ["rework_requests.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("number", name="uq_rw_register_number"),
        sa.UniqueConstraint("rework_id", name="uq_rw_register_rework_id"),
    )
    op.create_index("idx_rw_register_date", "rework_register_entries", ["entry_date"])
    op.create_index("idx_rw_register_status", "rework_register_entries", ["register_status"])

    # Импорт выполнится при первом обращении к регистру (ensure_imported).
    connection = op.get_bind()
    connection.execute(sa.text("INSERT INTO rework_number_seq (id, last_number) VALUES (1, 0)"))


def downgrade() -> None:
    op.drop_index("idx_rw_register_status", table_name="rework_register_entries")
    op.drop_index("idx_rw_register_date", table_name="rework_register_entries")
    op.drop_table("rework_register_entries")
    op.drop_table("rework_number_seq")
