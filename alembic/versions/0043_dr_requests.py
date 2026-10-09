"""Design request (DR / ЗР КТД) tables.

Revision ID: 0043_dr_requests
Revises: 0042_mr_requests
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0043_dr_requests"
down_revision = "0042_mr_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dr_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("project_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("rev", sa.String(64), nullable=False, server_default=""),
        sa.Column("has_appendix_a", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("spec_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("ncr_ref_text", sa.String(128), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("lead_designer_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("responsible_designer_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("ncr_id", UUID(as_uuid=True), sa.ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True),
        sa.Column("initiator_short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("revision_comment", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_dr_number"),
    )
    op.create_index("idx_dr_status", "dr_requests", ["status", "updated_at"])
    op.create_index("idx_dr_creator", "dr_requests", ["creator_id"])
    op.create_index("idx_dr_ncr", "dr_requests", ["ncr_id"])

    op.create_table(
        "dr_attachments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("dr_id", UUID(as_uuid=True), sa.ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("original_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("caption", sa.String(512), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("idx_dr_attachments_dr", "dr_attachments", ["dr_id", "sort_order"])

    op.create_table(
        "dr_lines",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("dr_id", UUID(as_uuid=True), sa.ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("drawing_no", sa.String(256), nullable=False, server_default=""),
        sa.Column("revision", sa.String(64), nullable=False, server_default=""),
        sa.Column("checked_note", sa.String(256), nullable=False, server_default=""),
    )
    op.create_index("idx_dr_lines_dr", "dr_lines", ["dr_id", "sort_order"])

    op.create_table(
        "dr_approvals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("dr_id", UUID(as_uuid=True), sa.ForeignKey("dr_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("dr_id", "role", name="uq_dr_approval_role"),
    )
    op.create_index("idx_dr_approvals_user", "dr_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_dr_approvals_user", table_name="dr_approvals")
    op.drop_table("dr_approvals")
    op.drop_index("idx_dr_lines_dr", table_name="dr_lines")
    op.drop_table("dr_lines")
    op.drop_index("idx_dr_attachments_dr", table_name="dr_attachments")
    op.drop_table("dr_attachments")
    op.drop_index("idx_dr_ncr", table_name="dr_requests")
    op.drop_index("idx_dr_creator", table_name="dr_requests")
    op.drop_index("idx_dr_status", table_name="dr_requests")
    op.drop_table("dr_requests")
