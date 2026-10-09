"""PR line temporary logistics assignee (paid / in_transit)."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0023_pr_line_logistics_assignee"
down_revision = "0022_pr_request_no"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "logistics_assignee_id"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("logistics_assignee_id", sa.UUID(), nullable=True),
        )
        op.create_foreign_key(
            "fk_pr_lines_logistics_assignee",
            "purchase_requisition_lines",
            "users",
            ["logistics_assignee_id"],
            ["id"],
        )
        op.create_index(
            "idx_pr_lines_logistics_assignee",
            "purchase_requisition_lines",
            ["logistics_assignee_id"],
        )


def downgrade() -> None:
    if _has_column("purchase_requisition_lines", "logistics_assignee_id"):
        op.drop_index("idx_pr_lines_logistics_assignee", table_name="purchase_requisition_lines")
        op.drop_constraint("fk_pr_lines_logistics_assignee", "purchase_requisition_lines", type_="foreignkey")
        op.drop_column("purchase_requisition_lines", "logistics_assignee_id")
