"""Project comments on phases/tasks and request linking."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0005_project_comments_requests"
down_revision = "0004_projects_module"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def upgrade() -> None:
    columns = _columns("project_comments")
    if "phase_id" not in columns:
        op.add_column(
            "project_comments",
            sa.Column("phase_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_phases.id", ondelete="CASCADE"), nullable=True),
        )
    if "task_id" not in columns:
        op.add_column(
            "project_comments",
            sa.Column("task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_tasks.id", ondelete="CASCADE"), nullable=True),
        )
    indexes = _indexes("project_comments")
    if "idx_project_comments_phase" not in indexes:
        op.create_index("idx_project_comments_phase", "project_comments", ["phase_id"])
    if "idx_project_comments_task" not in indexes:
        op.create_index("idx_project_comments_task", "project_comments", ["task_id"])


def downgrade() -> None:
    op.drop_index("idx_project_comments_task", table_name="project_comments")
    op.drop_index("idx_project_comments_phase", table_name="project_comments")
    op.drop_column("project_comments", "task_id")
    op.drop_column("project_comments", "phase_id")
