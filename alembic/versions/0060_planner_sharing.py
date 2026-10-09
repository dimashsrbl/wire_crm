"""Personal planner task sharing."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0060_planner_sharing"
down_revision = "0059_pr_change_requests"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def upgrade() -> None:
    if "personal_task_shares" not in _tables():
        op.create_table(
            "personal_task_shares",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("task_id", sa.UUID(), nullable=False),
            sa.Column("user_id", sa.UUID(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["task_id"], ["personal_tasks.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("task_id", "user_id", name="uq_personal_task_share"),
        )
        op.create_index("idx_personal_task_shares_user", "personal_task_shares", ["user_id"])
        op.create_index("idx_personal_task_shares_task", "personal_task_shares", ["task_id"])

    op.execute(
        sa.text(
            "ALTER TABLE personal_tasks "
            "ADD COLUMN IF NOT EXISTS visibility VARCHAR(16) NOT NULL DEFAULT 'private'"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE personal_tasks DROP COLUMN IF EXISTS visibility"))
    if "personal_task_shares" in _tables():
        op.drop_index("idx_personal_task_shares_task", table_name="personal_task_shares")
        op.drop_index("idx_personal_task_shares_user", table_name="personal_task_shares")
        op.drop_table("personal_task_shares")
