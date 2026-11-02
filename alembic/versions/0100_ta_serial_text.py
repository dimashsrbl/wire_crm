"""Акт: serial_number без лимита String(512) → Text.

Revision ID: 0100_ta_serial_text
Revises: 0099_shop_issues
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0100_ta_serial_text"
down_revision = "0099_shop_issues"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "transfer_act_lines",
        "serial_number",
        existing_type=sa.String(length=512),
        type_=sa.Text(),
        existing_nullable=False,
        server_default="",
    )


def downgrade() -> None:
    op.alter_column(
        "transfer_act_lines",
        "serial_number",
        existing_type=sa.Text(),
        type_=sa.String(length=512),
        existing_nullable=False,
        server_default="",
    )
