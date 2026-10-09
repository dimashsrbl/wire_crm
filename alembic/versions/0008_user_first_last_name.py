"""User first_name and last_name for PR and display."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0008_user_first_last_name"
down_revision = "0007_pr_module"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    columns = _columns("users")
    if "first_name" not in columns:
        op.add_column("users", sa.Column("first_name", sa.String(length=64), nullable=True))
    if "last_name" not in columns:
        op.add_column("users", sa.Column("last_name", sa.String(length=64), nullable=True))
    op.execute(
        """
        UPDATE users
        SET last_name = split_part(display_name, ' ', 1),
            first_name = NULLIF(trim(substring(display_name from position(' ' in display_name) + 1)), '')
        WHERE display_name IS NOT NULL
          AND position(' ' in display_name) > 0
          AND last_name IS NULL
          AND first_name IS NULL
        """
    )
    op.execute(
        """
        UPDATE users
        SET last_name = display_name
        WHERE display_name IS NOT NULL
          AND position(' ' in display_name) = 0
          AND last_name IS NULL
        """
    )


def downgrade() -> None:
    op.drop_column("users", "last_name")
    op.drop_column("users", "first_name")
