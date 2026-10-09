"""Rework (RW) requests — manufacturing rework form.

Revision ID: 0048_rework_requests
Revises: 0047_dwg_tech_stage
Create Date: 2026-08-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0048_rework_requests"
down_revision = "0047_dwg_tech_stage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rework_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("form_date", sa.Date(), nullable=True),
        sa.Column("reference_document", sa.String(512), nullable=False, server_default=""),
        sa.Column("product_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("what_to_change", sa.Text(), nullable=False, server_default=""),
        sa.Column("has_appendix_a", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("otk_head_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("qc_engineer_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("pm_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("tech_dir_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("workshop_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("master_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("initiator_short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("revision_comment", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_rw_number"),
    )
    op.create_index("idx_rw_status", "rework_requests", ["status", "updated_at"])
    op.create_index("idx_rw_creator", "rework_requests", ["creator_id"])

    op.create_table(
        "rework_lines",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "rework_id",
            UUID(as_uuid=True),
            sa.ForeignKey("rework_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("action", sa.String(1024), nullable=False, server_default=""),
        sa.Column("assembly_drawing", sa.String(256), nullable=False, server_default=""),
        sa.Column("assembly_rev", sa.String(64), nullable=False, server_default=""),
        sa.Column("component_no", sa.String(256), nullable=False, server_default=""),
        sa.Column("component_rev", sa.String(64), nullable=False, server_default=""),
        sa.Column("qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("completed_prod", sa.String(256), nullable=False, server_default=""),
        sa.Column("signed_qc", sa.String(256), nullable=False, server_default=""),
    )
    op.create_index("idx_rw_lines_rw", "rework_lines", ["rework_id", "sort_order"])

    op.create_table(
        "rework_attachments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "rework_id",
            UUID(as_uuid=True),
            sa.ForeignKey("rework_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("original_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("caption", sa.String(512), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("idx_rw_attachments_rw", "rework_attachments", ["rework_id", "sort_order"])

    op.create_table(
        "rework_approvals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "rework_id",
            UUID(as_uuid=True),
            sa.ForeignKey("rework_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("rework_id", "role", name="uq_rw_approval_role"),
    )
    op.create_index("idx_rw_approvals_user", "rework_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_rw_approvals_user", table_name="rework_approvals")
    op.drop_table("rework_approvals")
    op.drop_index("idx_rw_attachments_rw", table_name="rework_attachments")
    op.drop_table("rework_attachments")
    op.drop_index("idx_rw_lines_rw", table_name="rework_lines")
    op.drop_table("rework_lines")
    op.drop_index("idx_rw_creator", table_name="rework_requests")
    op.drop_index("idx_rw_status", table_name="rework_requests")
    op.drop_table("rework_requests")
