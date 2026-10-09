"""Несколько файлов и ступени лесенки в ознакомлении.

Revision ID: 0077_ack_files_steps
Revises: 0076_drawing_pdfs
Create Date: 2026-10-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0077_ack_files_steps"
down_revision = "0076_drawing_pdfs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ack_signers",
        sa.Column("step", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_table(
        "ack_files",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("sheet_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("original_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["sheet_id"], ["ack_sheets.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_ack_files_sheet", "ack_files", ["sheet_id", "sort_order"])
    op.execute(
        """
        INSERT INTO ack_files (id, sheet_id, sort_order, path, original_name, created_at)
        SELECT gen_random_uuid(), id, 0, order_file_path, COALESCE(NULLIF(order_file_name, ''), 'file'), now()
        FROM ack_sheets
        WHERE order_file_path IS NOT NULL AND btrim(order_file_path) <> ''
        """
    )


def downgrade() -> None:
    op.drop_index("idx_ack_files_sheet", table_name="ack_files")
    op.drop_table("ack_files")
    op.drop_column("ack_signers", "step")
