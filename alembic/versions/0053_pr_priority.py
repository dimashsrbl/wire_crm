"""PR: initiator form priority 1/2/3.

Revision ID: 0053_pr_priority
Revises: 0052_td_scan_files
Create Date: 2026-08-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0053_pr_priority"
down_revision = "0052_td_scan_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "purchase_requisitions",
        sa.Column("priority", sa.Integer(), nullable=False, server_default="2"),
    )


def downgrade() -> None:
    op.drop_column("purchase_requisitions", "priority")
