"""Add last_read_at to chat_members for unread message counts."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0014_chat_last_read"
down_revision = "0013_approval_task_started_at"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("chat_members", "last_read_at"):
        op.add_column(
            "chat_members",
            sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        )
        # Existing memberships: treat current history as already read
        op.execute(sa.text("UPDATE chat_members SET last_read_at = COALESCE(joined_at, NOW()) WHERE last_read_at IS NULL"))


def downgrade() -> None:
    if _has_column("chat_members", "last_read_at"):
        op.drop_column("chat_members", "last_read_at")
