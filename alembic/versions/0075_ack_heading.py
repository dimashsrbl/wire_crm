"""Заголовок листа ознакомления может быть длиннее номера приказа.

Revision ID: 0075_ack_heading
Revises: 0074_conference_bookings
Create Date: 2026-09-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0075_ack_heading"
down_revision = "0074_conference_bookings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "ack_sheets",
        "order_number",
        existing_type=sa.String(128),
        type_=sa.String(512),
        existing_nullable=False,
        existing_server_default="",
    )


def downgrade() -> None:
    op.alter_column(
        "ack_sheets",
        "order_number",
        existing_type=sa.String(512),
        type_=sa.String(128),
        existing_nullable=False,
        existing_server_default="",
    )
