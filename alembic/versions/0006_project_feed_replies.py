"""Project feed replies — parent_id on project_comments."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0006_project_feed_replies"
down_revision = "0005_project_comments_requests"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def upgrade() -> None:
    if "parent_id" not in _columns("project_comments"):
        op.add_column(
            "project_comments",
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("project_comments.id", ondelete="CASCADE"),
                nullable=True,
            ),
        )
    if "idx_project_comments_parent" not in _indexes("project_comments"):
        op.create_index("idx_project_comments_parent", "project_comments", ["parent_id"])


def downgrade() -> None:
    op.drop_index("idx_project_comments_parent", table_name="project_comments")
    op.drop_column("project_comments", "parent_id")
