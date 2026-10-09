"""User email for notification duplicates."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "0029_user_email"
down_revision = "0028_pr_register_cost"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    columns = _columns("users")
    if "email" not in columns:
        op.add_column("users", sa.Column("email", sa.String(length=256), nullable=True))
    if "email_notifications" not in columns:
        op.add_column(
            "users",
            sa.Column("email_notifications", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )
    # уникальность только для заполненных email
    bind = op.get_bind()
    insp = inspect(bind)
    indexes = {ix["name"] for ix in insp.get_indexes("users")}
    if "uq_users_email_lower" not in indexes:
        op.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower
            ON users (lower(email))
            WHERE email IS NOT NULL AND btrim(email) <> ''
            """
        )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_email_lower")
    columns = _columns("users")
    if "email_notifications" in columns:
        op.drop_column("users", "email_notifications")
    if "email" in columns:
        op.drop_column("users", "email")
