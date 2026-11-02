"""Имя из Face ID в журнале склада, без привязки к пользователю CRM.

Revision ID: 0088_wh_issue_face_name
Revises: 0087_wh_issue_return
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0088_wh_issue_face_name"
down_revision = "0087_wh_issue_return"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "wh_issue_log",
        "recipient_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "wh_issue_log",
        "recipient_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
