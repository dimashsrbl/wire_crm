"""Акт приёма-передачи (цех → склад).

Revision ID: 0090_transfer_acts
Revises: 0089_ack_edit_reason
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0090_transfer_acts"
down_revision = "0089_ack_edit_reason"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "transfer_acts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("form_date", sa.Date(), nullable=True),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("workshop_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("revision_comment", sa.Text(), nullable=True),
        sa.Column("xlsx_path", sa.String(512), nullable=False, server_default=""),
        sa.Column("docx_path", sa.String(512), nullable=False, server_default=""),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_transfer_act_number"),
    )
    op.create_index("idx_transfer_acts_status", "transfer_acts", ["status", "updated_at"])
    op.create_index("idx_transfer_acts_creator", "transfer_acts", ["creator_id"])

    op.create_table(
        "transfer_act_lines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "act_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transfer_acts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("description", sa.String(1024), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("comments", sa.String(512), nullable=False, server_default=""),
        sa.Column("qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("project", sa.String(128), nullable=False, server_default=""),
        sa.Column("serial_number", sa.String(512), nullable=False, server_default=""),
    )
    op.create_index("idx_transfer_act_lines_act", "transfer_act_lines", ["act_id", "sort_order"])

    op.create_table(
        "transfer_act_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "act_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transfer_acts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("act_id", "role", name="uq_transfer_act_approval_role"),
    )
    op.create_index("idx_transfer_act_approvals_user", "transfer_act_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_table("transfer_act_approvals")
    op.drop_table("transfer_act_lines")
    op.drop_table("transfer_acts")
