"""Add PR product_url, PR urgency_days and approval task multi-attachments."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0016_pr_url_urgency_attachments"
down_revision = "0015_pr_line_review"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def _has_table(table: str) -> bool:
    return table in set(inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "product_url"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("product_url", sa.String(length=1024), nullable=True),
        )
    if not _has_column("purchase_requisitions", "urgency_days"):
        op.add_column(
            "purchase_requisitions",
            sa.Column("urgency_days", sa.Integer(), nullable=True),
        )
    if not _has_table("approval_task_attachments"):
        op.create_table(
            "approval_task_attachments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "task_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("approval_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("path", sa.String(length=512), nullable=False),
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index(
            "idx_approval_task_attachments_task",
            "approval_task_attachments",
            ["task_id", "created_at"],
        )


def downgrade() -> None:
    if _has_table("approval_task_attachments"):
        op.drop_index("idx_approval_task_attachments_task", table_name="approval_task_attachments")
        op.drop_table("approval_task_attachments")
    if _has_column("purchase_requisitions", "urgency_days"):
        op.drop_column("purchase_requisitions", "urgency_days")
    if _has_column("purchase_requisition_lines", "product_url"):
        op.drop_column("purchase_requisition_lines", "product_url")
