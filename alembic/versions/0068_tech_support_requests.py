"""Заявки в техподдержку."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0068_tech_support_requests"
down_revision = "0067_mr_edit_unlock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ts_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("title", sa.String(512), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(64), nullable=False, server_default="other"),
        sa.Column("status", sa.String(32), nullable=False, server_default="open"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("admin_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("resolution_comment", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_ts_number"),
    )
    op.create_index("idx_ts_status", "ts_requests", ["status", "updated_at"])
    op.create_index("idx_ts_creator", "ts_requests", ["creator_id"])


def downgrade() -> None:
    op.drop_index("idx_ts_creator", table_name="ts_requests")
    op.drop_index("idx_ts_status", table_name="ts_requests")
    op.drop_table("ts_requests")
