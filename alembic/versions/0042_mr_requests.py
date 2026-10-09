"""Manufacturing requests (ПЗ / MR) tables.

Revision ID: 0042_mr_requests
Revises: 0041_bom_column_view_perms
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0042_mr_requests"
down_revision = "0041_bom_column_view_perms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mr_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("project_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("rev", sa.String(64), nullable=False, server_default=""),
        sa.Column("pti_ecp_no", sa.String(128), nullable=False, server_default=""),
        sa.Column("for_project", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("for_workshop", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tech_stock", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("basis", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("assignee_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ncr_id", UUID(as_uuid=True), sa.ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True),
        sa.Column("initiator_short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("reject_comment", sa.Text(), nullable=True),
        sa.Column("om_scan_path", sa.String(512), nullable=True),
        sa.Column("om_scan_name", sa.String(256), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("om_print_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_mr_number"),
    )
    op.create_index("idx_mr_status", "mr_requests", ["status", "updated_at"])
    op.create_index("idx_mr_assignee", "mr_requests", ["assignee_id"])
    op.create_index("idx_mr_ncr", "mr_requests", ["ncr_id"])

    op.create_table(
        "mr_lines",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("mr_id", UUID(as_uuid=True), sa.ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("name", sa.String(512), nullable=False, server_default=""),
        sa.Column("drawing_no", sa.String(256), nullable=False, server_default=""),
        sa.Column("edition", sa.String(64), nullable=False, server_default=""),
        sa.Column("qty", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("idx_mr_lines_mr", "mr_lines", ["mr_id", "sort_order"])

    op.create_table(
        "mr_approvals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("mr_id", UUID(as_uuid=True), sa.ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("mr_id", "role", name="uq_mr_approval_role"),
    )
    op.create_index("idx_mr_approvals_user", "mr_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_mr_approvals_user", table_name="mr_approvals")
    op.drop_table("mr_approvals")
    op.drop_index("idx_mr_lines_mr", table_name="mr_lines")
    op.drop_table("mr_lines")
    op.drop_index("idx_mr_ncr", table_name="mr_requests")
    op.drop_index("idx_mr_assignee", table_name="mr_requests")
    op.drop_index("idx_mr_status", table_name="mr_requests")
    op.drop_table("mr_requests")
