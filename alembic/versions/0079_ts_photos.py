"""Фото к заявкам техподдержки.

Revision ID: 0079_ts_photos
Revises: 0078_pr_buyer_prices
Create Date: 2026-10-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0079_ts_photos"
down_revision = "0078_pr_buyer_prices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ts_photos",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("ts_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("original_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["ts_id"], ["ts_requests.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_ts_photos_request", "ts_photos", ["ts_id", "sort_order"])


def downgrade() -> None:
    op.drop_index("idx_ts_photos_request", table_name="ts_photos")
    op.drop_table("ts_photos")
