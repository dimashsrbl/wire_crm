"""Несколько PDF у одного чертежа.

Revision ID: 0076_drawing_pdfs
Revises: 0075_ack_heading
Create Date: 2026-10-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0076_drawing_pdfs"
down_revision = "0075_ack_heading"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "drawing_pdfs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("drawing_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("original_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["drawing_id"], ["drawing_requests.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_dwg_pdfs_drawing", "drawing_pdfs", ["drawing_id", "sort_order"])
    op.execute(
        """
        INSERT INTO drawing_pdfs (id, drawing_id, sort_order, path, original_name, created_at)
        SELECT gen_random_uuid(), id, 0, pdf_path, COALESCE(NULLIF(pdf_name, ''), 'drawing.pdf'), now()
        FROM drawing_requests
        WHERE pdf_path IS NOT NULL AND btrim(pdf_path) <> ''
        """
    )


def downgrade() -> None:
    op.drop_index("idx_dwg_pdfs_drawing", table_name="drawing_pdfs")
    op.drop_table("drawing_pdfs")
