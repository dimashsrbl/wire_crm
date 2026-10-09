"""Project checklist tree: items, comments, attachments."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0033_project_checklist"
down_revision = "0032_pr_approval_customization"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _tables()
    if "project_checklist_items" not in tables:
        op.create_table(
            "project_checklist_items",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("project_checklist_items.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("title", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("is_done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("assignee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_pcl_items_project", "project_checklist_items", ["project_id", "sort_order"])
        op.create_index("idx_pcl_items_parent", "project_checklist_items", ["parent_id"])
        op.create_index("idx_pcl_items_assignee", "project_checklist_items", ["assignee_id"])

    if "project_checklist_comments" not in _tables():
        op.create_table(
            "project_checklist_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "item_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("project_checklist_items.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_pcl_comments_item", "project_checklist_comments", ["item_id", "created_at"])

    if "project_checklist_attachments" not in _tables():
        op.create_table(
            "project_checklist_attachments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "item_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("project_checklist_items.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("uploaded_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("path", sa.String(length=1024), nullable=False),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_pcl_attachments_item", "project_checklist_attachments", ["item_id"])


def downgrade() -> None:
    tables = _tables()
    if "project_checklist_attachments" in tables:
        op.drop_table("project_checklist_attachments")
    if "project_checklist_comments" in tables:
        op.drop_table("project_checklist_comments")
    if "project_checklist_items" in tables:
        op.drop_table("project_checklist_items")
