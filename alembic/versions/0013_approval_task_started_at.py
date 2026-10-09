"""Track when an approval task becomes active (started_at) for duration analytics."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0013_approval_task_started_at"
down_revision = "0012_request_type_other"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("approval_tasks", "started_at"):
        op.add_column(
            "approval_tasks",
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    if _has_column("approval_tasks", "started_at"):
        op.drop_column("approval_tasks", "started_at")

