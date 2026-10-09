"""Закупщик заполняет цены до печати PR.

Revision ID: 0078_pr_buyer_prices
Revises: 0077_ack_files_steps
Create Date: 2026-10-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0078_pr_buyer_prices"
down_revision = "0077_ack_files_steps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "purchase_requisitions",
        sa.Column("buyer_sets_prices", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("purchase_requisitions", "buyer_sets_prices")
