"""WH journal: soft-delete выдачи с обязательным комментарием.

Revision ID: 0095_wh_issue_soft_delete
Revises: 0094_ncr_supplier_name
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0095_wh_issue_soft_delete"
down_revision = "0094_ncr_supplier_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("wh_issue_log", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "wh_issue_log",
        sa.Column("deleted_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column("wh_issue_log", sa.Column("delete_comment", sa.Text(), nullable=False, server_default=""))
    op.create_index("idx_wh_issue_log_deleted", "wh_issue_log", ["deleted_at"])


def downgrade() -> None:
    op.drop_index("idx_wh_issue_log_deleted", table_name="wh_issue_log")
    op.drop_column("wh_issue_log", "delete_comment")
    op.drop_column("wh_issue_log", "deleted_by_id")
    op.drop_column("wh_issue_log", "deleted_at")
