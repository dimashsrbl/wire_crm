"""Журнал выдачи со склада.

Revision ID: 0086_wh_issue_log
Revises: 0085_ecp_ncr
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0086_wh_issue_log"
down_revision = "0085_ecp_ncr"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "wh_issue_log" in insp.get_table_names():
        return
    op.create_table(
        "wh_issue_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("item_name", sa.String(512), nullable=False),
        sa.Column("qty", sa.String(64), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("issuer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recipient_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("recipient_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("face_score", sa.String(32), nullable=False, server_default=""),
        sa.Column("face_check_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_wh_issue_log_created", "wh_issue_log", ["created_at"])
    op.create_index("idx_wh_issue_log_recipient", "wh_issue_log", ["recipient_id"])
    op.create_index("idx_wh_issue_log_item", "wh_issue_log", ["item_name"])


def downgrade() -> None:
    op.drop_index("idx_wh_issue_log_item", table_name="wh_issue_log")
    op.drop_index("idx_wh_issue_log_recipient", table_name="wh_issue_log")
    op.drop_index("idx_wh_issue_log_created", table_name="wh_issue_log")
    op.drop_table("wh_issue_log")
