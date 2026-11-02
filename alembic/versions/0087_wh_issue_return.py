"""Возврат в журнале склада.

Revision ID: 0087_wh_issue_return
Revises: 0086_wh_issue_log
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0087_wh_issue_return"
down_revision = "0086_wh_issue_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("wh_issue_log")}
    if "expect_return" not in cols:
        op.add_column(
            "wh_issue_log",
            sa.Column("expect_return", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    if "comment" not in cols:
        op.add_column(
            "wh_issue_log",
            sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        )
    if "returned_at" not in cols:
        op.add_column("wh_issue_log", sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True))
    if "returned_by_id" not in cols:
        op.add_column(
            "wh_issue_log",
            sa.Column("returned_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key("fk_wh_issue_log_returned_by", "wh_issue_log", "users", ["returned_by_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_wh_issue_log_returned_by", "wh_issue_log", type_="foreignkey")
    op.drop_column("wh_issue_log", "returned_by_id")
    op.drop_column("wh_issue_log", "returned_at")
    op.drop_column("wh_issue_log", "comment")
    op.drop_column("wh_issue_log", "expect_return")
