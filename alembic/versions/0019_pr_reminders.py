"""PR reminder flags: urgency and logistics day-before notifications."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0019_pr_reminders"
down_revision = "0018_pr_line_logistics"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisitions", "urgency_reminder_sent_at"):
        op.add_column(
            "purchase_requisitions",
            sa.Column("urgency_reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
        )
    if not _has_column("purchase_requisition_lines", "logistics_reminder_sent_at"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("logistics_reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    if _has_column("purchase_requisition_lines", "logistics_reminder_sent_at"):
        op.drop_column("purchase_requisition_lines", "logistics_reminder_sent_at")
    if _has_column("purchase_requisitions", "urgency_reminder_sent_at"):
        op.drop_column("purchase_requisitions", "urgency_reminder_sent_at")
