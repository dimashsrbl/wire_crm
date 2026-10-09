"""Project plan blocks + rich request checklist tree."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0034_plan_and_request_checklist"
down_revision = "0033_project_checklist"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    tables = _tables()

    if "project_plan_blocks" not in tables:
        op.create_table(
            "project_plan_blocks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "project_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("color", sa.String(length=32), nullable=False, server_default="teal"),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_plan_blocks_project", "project_plan_blocks", ["project_id", "sort_order"])

    if "project_checklist_items" in _tables() and "block_id" not in _columns("project_checklist_items"):
        op.add_column(
            "project_checklist_items",
            sa.Column(
                "block_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("project_plan_blocks.id", ondelete="CASCADE"),
                nullable=True,
            ),
        )
        op.create_index("idx_pcl_items_block", "project_checklist_items", ["block_id"])

    if "request_checklist_items" not in _tables():
        op.create_table(
            "request_checklist_items",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "request_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("requests.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "parent_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("request_checklist_items.id", ondelete="CASCADE"),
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
        op.create_index("idx_rcl_items_request", "request_checklist_items", ["request_id", "sort_order"])
        op.create_index("idx_rcl_items_parent", "request_checklist_items", ["parent_id"])

    if "request_checklist_comments" not in _tables():
        op.create_table(
            "request_checklist_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "item_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("request_checklist_items.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_rcl_comments_item", "request_checklist_comments", ["item_id", "created_at"])

    if "request_checklist_attachments" not in _tables():
        op.create_table(
            "request_checklist_attachments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "item_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("request_checklist_items.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("uploaded_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("path", sa.String(length=1024), nullable=False),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_rcl_attachments_item", "request_checklist_attachments", ["item_id"])


def downgrade() -> None:
    tables = _tables()
    for t in (
        "request_checklist_attachments",
        "request_checklist_comments",
        "request_checklist_items",
    ):
        if t in tables:
            op.drop_table(t)
    if "project_checklist_items" in _tables() and "block_id" in _columns("project_checklist_items"):
        op.drop_index("idx_pcl_items_block", table_name="project_checklist_items")
        op.drop_column("project_checklist_items", "block_id")
    if "project_plan_blocks" in _tables():
        op.drop_table("project_plan_blocks")
