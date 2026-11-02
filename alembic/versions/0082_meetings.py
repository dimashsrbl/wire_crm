"""Собрания и их участники.

Revision ID: 0082_meetings
Revises: 0081_ecp_requests_shape
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0082_meetings"
down_revision = "0081_ecp_requests_shape"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("meetings"):
        op.create_table(
            "meetings",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("agenda", sa.Text(), nullable=False, server_default=""),
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("place_kind", sa.String(length=16), nullable=False, server_default="conference"),
            sa.Column("place", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("organizer_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("conference_booking_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="scheduled"),
            sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(["organizer_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["conference_booking_id"], ["conference_bookings.id"], ondelete="SET NULL"),
            sa.UniqueConstraint("conference_booking_id", name="uq_meetings_conference_booking"),
        )
        op.create_index("idx_meetings_start", "meetings", ["start_at"])
        op.create_index("idx_meetings_organizer", "meetings", ["organizer_id"])
        op.create_index("idx_meetings_reminder", "meetings", ["status", "reminder_sent_at", "start_at"])
    if not insp.has_table("meeting_participants"):
        op.create_table(
            "meeting_participants",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.ForeignKeyConstraint(["meeting_id"], ["meetings.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("meeting_id", "user_id", name="uq_meeting_participant"),
        )
        op.create_index("idx_meeting_participants_user", "meeting_participants", ["user_id"])


def downgrade() -> None:
    op.drop_table("meeting_participants")
    op.drop_table("meetings")
