"""Drawing approval chain (DWG / чертежи).

Revision ID: 0046_drawing_requests
Revises: 0045_mr_dr_cost_code
Create Date: 2026-08-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0046_drawing_requests"
down_revision = "0045_mr_dr_cost_code"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "drawing_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("title", sa.String(512), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("drawing_type", sa.String(256), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("lead_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("configurator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("pdf_path", sa.String(512), nullable=True),
        sa.Column("pdf_name", sa.String(256), nullable=True),
        sa.Column("creator_comment", sa.Text(), nullable=True),
        sa.Column("lead_comment", sa.Text(), nullable=True),
        sa.Column("revision_comment", sa.Text(), nullable=True),
        sa.Column("initiator_short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_dwg_number"),
    )
    op.create_index("idx_dwg_status", "drawing_requests", ["status", "updated_at"])
    op.create_index("idx_dwg_creator", "drawing_requests", ["creator_id"])

    op.create_table(
        "drawing_approvals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "drawing_id",
            UUID(as_uuid=True),
            sa.ForeignKey("drawing_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("drawing_id", "role", name="uq_dwg_approval_role"),
    )
    op.create_index("idx_dwg_approvals_user", "drawing_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_dwg_approvals_user", table_name="drawing_approvals")
    op.drop_table("drawing_approvals")
    op.drop_index("idx_dwg_creator", table_name="drawing_requests")
    op.drop_index("idx_dwg_status", table_name="drawing_requests")
    op.drop_table("drawing_requests")
