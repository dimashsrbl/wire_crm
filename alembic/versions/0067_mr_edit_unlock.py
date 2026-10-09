"""MR: разблокировка редактирования после одобрения админом."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0067_mr_edit_unlock"
down_revision = "0066_dr_edit_unlock"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "mr_requests" in _tables() and "initiator_edit_unlocked_at" not in _columns("mr_requests"):
        op.add_column(
            "mr_requests",
            sa.Column("initiator_edit_unlocked_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    if "mr_requests" in _tables() and "initiator_edit_unlocked_at" in _columns("mr_requests"):
        op.drop_column("mr_requests", "initiator_edit_unlocked_at")
