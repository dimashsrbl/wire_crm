"""Project feed/comment multi-file attachments."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision = "0020_project_comment_attachments"
down_revision = "0019_pr_reminders"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table("project_comment_attachments"):
        return
    op.create_table(
        "project_comment_attachments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "comment_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_comments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("uploaded_by_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "idx_project_comment_attachments_comment",
        "project_comment_attachments",
        ["comment_id", "created_at"],
    )


def downgrade() -> None:
    if not _has_table("project_comment_attachments"):
        return
    op.drop_index("idx_project_comment_attachments_comment", table_name="project_comment_attachments")
    op.drop_table("project_comment_attachments")
