"""Purchase requisition (PR) module."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0007_pr_module"
down_revision = "0006_project_feed_replies"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def upgrade() -> None:
    tables = _tables()
    if "pr_number_seq" not in tables:
        op.create_table(
            "pr_number_seq",
            sa.Column("year", sa.Integer(), nullable=False),
            sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
            sa.PrimaryKeyConstraint("year"),
        )
    if "purchase_requisitions" not in tables:
        op.create_table(
            "purchase_requisitions",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("number", sa.String(length=32), nullable=False),
            sa.Column("creator_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("direct_manager_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("request_reason", sa.Text(), nullable=True),
            sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["creator_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["direct_manager_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("number"),
        )
    if "purchase_requisitions" in _tables() and "idx_pr_creator" not in _indexes("purchase_requisitions"):
        op.create_index("idx_pr_creator", "purchase_requisitions", ["creator_id", "created_at"])
    if "purchase_requisition_lines" not in _tables():
        op.create_table(
            "purchase_requisition_lines",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("requisition_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("item_name", sa.String(length=512), nullable=False),
            sa.Column("specification", sa.Text(), nullable=False, server_default=""),
            sa.Column("unit", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("quantity", sa.String(length=64), nullable=False, server_default=""),
            sa.ForeignKeyConstraint(["requisition_id"], ["purchase_requisitions.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "purchase_requisition_lines" in _tables() and "idx_pr_lines_pr" not in _indexes("purchase_requisition_lines"):
        op.create_index("idx_pr_lines_pr", "purchase_requisition_lines", ["requisition_id", "sort_order"])


def downgrade() -> None:
    op.drop_index("idx_pr_lines_pr", table_name="purchase_requisition_lines")
    op.drop_table("purchase_requisition_lines")
    op.drop_index("idx_pr_creator", table_name="purchase_requisitions")
    op.drop_table("purchase_requisitions")
    op.drop_table("pr_number_seq")
