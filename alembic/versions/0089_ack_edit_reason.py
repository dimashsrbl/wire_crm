"""Причина редактирования листа ознакомления.

Revision ID: 0089_ack_edit_reason
Revises: 0088_wh_issue_face_name
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0089_ack_edit_reason"
down_revision = "0088_wh_issue_face_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("ack_sheets")}
    if "edit_reason" not in cols:
        op.add_column(
            "ack_sheets",
            sa.Column("edit_reason", sa.Text(), nullable=False, server_default=""),
        )
    if "edited_at" not in cols:
        op.add_column("ack_sheets", sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("ack_sheets", "edited_at")
    op.drop_column("ack_sheets", "edit_reason")
