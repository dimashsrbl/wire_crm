"""Project comments on phases/tasks and request linking."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_project_comments_requests"
down_revision = "0004_projects_module"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_comments",
        sa.Column("phase_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_phases.id", ondelete="CASCADE"), nullable=True),
    )
    op.add_column(
        "project_comments",
        sa.Column("task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_tasks.id", ondelete="CASCADE"), nullable=True),
    )
    op.create_index("idx_project_comments_phase", "project_comments", ["phase_id"])
    op.create_index("idx_project_comments_task", "project_comments", ["task_id"])


def downgrade() -> None:
    op.drop_index("idx_project_comments_task", table_name="project_comments")
    op.drop_index("idx_project_comments_phase", table_name="project_comments")
    op.drop_column("project_comments", "task_id")
    op.drop_column("project_comments", "phase_id")
