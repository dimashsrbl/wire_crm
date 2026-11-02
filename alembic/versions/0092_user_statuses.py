"""Статусы сотрудников на 24 часа.

Revision ID: 0092_user_statuses
Revises: 0091_notification_threads
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0092_user_statuses"
down_revision = "0091_notification_threads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_statuses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("text", sa.String(280), nullable=False),
        sa.Column("mood", sa.String(16), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("idx_user_statuses_expires", "user_statuses", ["expires_at"])
    op.create_index("idx_user_statuses_user_created", "user_statuses", ["user_id", "created_at"])
    # Один активный статус на пользователя — уникальный частичный индекс неудобен в alembic без raw SQL;
    # сервис удаляет предыдущие при публикации.


def downgrade() -> None:
    op.drop_index("idx_user_statuses_user_created", table_name="user_statuses")
    op.drop_index("idx_user_statuses_expires", table_name="user_statuses")
    op.drop_table("user_statuses")
