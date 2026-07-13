"""Project feed replies — parent_id on project_comments."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_project_feed_replies"
down_revision = "0005_project_comments_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_comments",
        sa.Column(
            "parent_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("project_comments.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("idx_project_comments_parent", "project_comments", ["parent_id"])


def downgrade() -> None:
    op.drop_index("idx_project_comments_parent", table_name="project_comments")
    op.drop_column("project_comments", "parent_id")
