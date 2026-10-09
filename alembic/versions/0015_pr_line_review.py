"""Add per-line procurement review (decision + comment) to PR lines."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0015_pr_line_review"
down_revision = "0014_chat_last_read"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "review_decision"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("review_decision", sa.String(length=16), nullable=True),
        )
    if not _has_column("purchase_requisition_lines", "review_comment"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("review_comment", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("purchase_requisition_lines", "review_comment"):
        op.drop_column("purchase_requisition_lines", "review_comment")
    if _has_column("purchase_requisition_lines", "review_decision"):
        op.drop_column("purchase_requisition_lines", "review_decision")
