"""Add logistics tracking fields on PR lines (after payment receipt)."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0018_pr_line_logistics"
down_revision = "0017_pr_payments"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "logistics_status"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("logistics_status", sa.String(length=32), nullable=True),
        )
    if not _has_column("purchase_requisition_lines", "logistics_due_date"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("logistics_due_date", sa.Date(), nullable=True),
        )
    if not _has_column("purchase_requisition_lines", "logistics_eta_days"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("logistics_eta_days", sa.Integer(), nullable=True),
        )


def downgrade() -> None:
    if _has_column("purchase_requisition_lines", "logistics_eta_days"):
        op.drop_column("purchase_requisition_lines", "logistics_eta_days")
    if _has_column("purchase_requisition_lines", "logistics_due_date"):
        op.drop_column("purchase_requisition_lines", "logistics_due_date")
    if _has_column("purchase_requisition_lines", "logistics_status"):
        op.drop_column("purchase_requisition_lines", "logistics_status")
