"""Rework: cost_code + project_name for Word header.

Revision ID: 0055_rw_cost_code
Revises: 0054_rw_register
Create Date: 2026-08-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0055_rw_cost_code"
down_revision = "0054_rw_register"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rework_requests", sa.Column("project_name", sa.String(length=256), nullable=False, server_default=""))
    op.add_column(
        "rework_requests",
        sa.Column("cost_code", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_rw_cost_code",
        "rework_requests",
        "pr_cost_codes",
        ["cost_code"],
        ["code"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_rw_cost_code", "rework_requests", type_="foreignkey")
    op.drop_column("rework_requests", "cost_code")
    op.drop_column("rework_requests", "project_name")
