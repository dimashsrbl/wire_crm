"""Warehouse material requests from Rework (master → warehouse head).

Revision ID: 0050_wh_requests
Revises: 0049_rw_ncr_link
Create Date: 2026-08-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0050_wh_requests"
down_revision = "0049_rw_ncr_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wh_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="await_wh_head"),
        sa.Column("rework_id", UUID(as_uuid=True), sa.ForeignKey("rework_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("wh_head_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("issuer_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("issue_comment", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_wh_number"),
    )
    op.create_index("idx_wh_status", "wh_requests", ["status", "updated_at"])
    op.create_index("idx_wh_rework", "wh_requests", ["rework_id"])
    op.create_index("idx_wh_creator", "wh_requests", ["creator_id"])
    op.create_index("idx_wh_head", "wh_requests", ["wh_head_id"])

    op.create_table(
        "wh_lines",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("wh_id", UUID(as_uuid=True), sa.ForeignKey("wh_requests.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("name", sa.String(512), nullable=False, server_default=""),
        sa.Column("qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("note", sa.String(512), nullable=False, server_default=""),
    )
    op.create_index("idx_wh_lines_wh", "wh_lines", ["wh_id", "sort_order"])


def downgrade() -> None:
    op.drop_index("idx_wh_lines_wh", table_name="wh_lines")
    op.drop_table("wh_lines")
    op.drop_index("idx_wh_head", table_name="wh_requests")
    op.drop_index("idx_wh_creator", table_name="wh_requests")
    op.drop_index("idx_wh_rework", table_name="wh_requests")
    op.drop_index("idx_wh_status", table_name="wh_requests")
    op.drop_table("wh_requests")
