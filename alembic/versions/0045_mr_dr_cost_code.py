"""Add cost_code to MR and DR (same PR cost-code catalog).

Revision ID: 0045_mr_dr_cost_code
Revises: 0044_mr_form_category
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045_mr_dr_cost_code"
down_revision = "0044_mr_form_category"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mr_requests",
        sa.Column("cost_code", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_mr_cost_code",
        "mr_requests",
        "pr_cost_codes",
        ["cost_code"],
        ["code"],
        ondelete="SET NULL",
    )
    op.add_column(
        "dr_requests",
        sa.Column("cost_code", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_dr_cost_code",
        "dr_requests",
        "pr_cost_codes",
        ["cost_code"],
        ["code"],
        ondelete="SET NULL",
    )
    # Best-effort match existing free-text project_name to a cost code title/code
    op.execute(
        """
        UPDATE mr_requests m
        SET cost_code = c.code,
            project_name = CASE
                WHEN COALESCE(c.title, '') <> '' THEN c.code || ' — ' || c.title
                ELSE c.code
            END
        FROM pr_cost_codes c
        WHERE m.cost_code IS NULL
          AND (
            lower(trim(m.project_name)) = lower(c.code)
            OR lower(trim(m.project_name)) = lower(c.title)
            OR lower(trim(m.project_name)) = lower(c.code || ' — ' || c.title)
          )
        """
    )
    op.execute(
        """
        UPDATE dr_requests d
        SET cost_code = c.code,
            project_name = CASE
                WHEN COALESCE(c.title, '') <> '' THEN c.code || ' — ' || c.title
                ELSE c.code
            END
        FROM pr_cost_codes c
        WHERE d.cost_code IS NULL
          AND (
            lower(trim(d.project_name)) = lower(c.code)
            OR lower(trim(d.project_name)) = lower(c.title)
            OR lower(trim(d.project_name)) = lower(c.code || ' — ' || c.title)
          )
        """
    )


def downgrade() -> None:
    op.drop_constraint("fk_dr_cost_code", "dr_requests", type_="foreignkey")
    op.drop_column("dr_requests", "cost_code")
    op.drop_constraint("fk_mr_cost_code", "mr_requests", type_="foreignkey")
    op.drop_column("mr_requests", "cost_code")
