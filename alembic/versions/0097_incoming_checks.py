"""Входной контроль ОТК: список передачи материалов на склад.

Revision ID: 0097_incoming_checks
Revises: 0096_otk_datasheets
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0097_incoming_checks"
down_revision = "0096_otk_datasheets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incoming_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("project_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("project_number", sa.String(128), nullable=False, server_default=""),
        sa.Column("supplier", sa.String(256), nullable=False, server_default=""),
        sa.Column("invoice_no", sa.String(128), nullable=False, server_default=""),
        sa.Column("inspection_date", sa.Date(), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False, server_default=""),
        sa.Column("warehouse_signer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("warehouse_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("number", name="uq_incoming_check_number"),
    )
    op.create_index("idx_incoming_checks_status", "incoming_checks", ["status", "updated_at"])
    op.create_index("idx_incoming_checks_creator", "incoming_checks", ["creator_id"])
    op.create_table(
        "incoming_check_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "check_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("incoming_checks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("description", sa.String(1024), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("invoice_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("actual_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("transfer_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("hold_qty", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("idx_incoming_check_lines_check", "incoming_check_lines", ["check_id", "sort_order"])


def downgrade() -> None:
    op.drop_index("idx_incoming_check_lines_check", table_name="incoming_check_lines")
    op.drop_table("incoming_check_lines")
    op.drop_index("idx_incoming_checks_creator", table_name="incoming_checks")
    op.drop_index("idx_incoming_checks_status", table_name="incoming_checks")
    op.drop_table("incoming_checks")
