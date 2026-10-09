"""Бронирование конференц-зала.

Revision ID: 0074_conference_bookings
Revises: 0073_ncr_register_entries
Create Date: 2026-09-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0074_conference_bookings"
down_revision = "0073_ncr_register_entries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conference_bookings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_conference_start", "conference_bookings", ["start_at"])
    op.create_index("idx_conference_user", "conference_bookings", ["user_id"])


def downgrade() -> None:
    op.drop_index("idx_conference_user", table_name="conference_bookings")
    op.drop_index("idx_conference_start", table_name="conference_bookings")
    op.drop_table("conference_bookings")
