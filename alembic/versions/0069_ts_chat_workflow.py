"""Техподдержка: чат, статус «принята», дедлайн."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0069_ts_chat_workflow"
down_revision = "0068_tech_support_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ts_requests", sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ts_requests", sa.Column("due_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        """
        UPDATE ts_requests
        SET accepted_at = started_at
        WHERE status IN ('in_progress', 'closed') AND accepted_at IS NULL AND started_at IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_column("ts_requests", "due_at")
    op.drop_column("ts_requests", "accepted_at")
