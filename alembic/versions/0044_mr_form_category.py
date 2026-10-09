"""MR form sync: category instead of flags/PTI.

Revision ID: 0044_mr_form_category
Revises: 0043_dr_requests
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044_mr_form_category"
down_revision = "0043_dr_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mr_requests",
        sa.Column("category", sa.String(length=128), nullable=False, server_default=""),
    )
    # Backfill from previous purpose flags
    op.execute(
        """
        UPDATE mr_requests
        SET category = CASE
            WHEN tech_stock THEN 'Технологический запас / Overconsumption'
            WHEN for_workshop OR for_project THEN 'Для цеха / Workshop need'
            ELSE ''
        END
        WHERE COALESCE(category, '') = ''
        """
    )
    op.drop_column("mr_requests", "pti_ecp_no")
    op.drop_column("mr_requests", "for_project")
    op.drop_column("mr_requests", "for_workshop")
    op.drop_column("mr_requests", "tech_stock")


def downgrade() -> None:
    op.add_column(
        "mr_requests",
        sa.Column("pti_ecp_no", sa.String(length=128), nullable=False, server_default=""),
    )
    op.add_column(
        "mr_requests",
        sa.Column("for_project", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "mr_requests",
        sa.Column("for_workshop", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "mr_requests",
        sa.Column("tech_stock", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.execute(
        """
        UPDATE mr_requests
        SET tech_stock = (category ILIKE '%запас%' OR category ILIKE '%overconsumption%'),
            for_workshop = (category ILIKE '%цех%' OR category ILIKE '%workshop%')
        """
    )
    op.drop_column("mr_requests", "category")
