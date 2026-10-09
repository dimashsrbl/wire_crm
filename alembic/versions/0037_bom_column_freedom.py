"""bom column freedom: is_position + department edit permissions

Revision ID: 0037_bom_column_freedom
Revises: 0036_bom_editable_formulas
Create Date: 2026-08-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0037_bom_column_freedom"
down_revision = "0036_bom_editable_formulas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "bom_lots",
        sa.Column("is_position", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_table(
        "bom_column_permissions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "lot_id",
            UUID(as_uuid=True),
            sa.ForeignKey("bom_lots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "department_id",
            UUID(as_uuid=True),
            sa.ForeignKey("departments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("lot_id", "department_id", name="uq_bom_col_perm_lot_dept"),
    )
    op.create_index("idx_bom_col_perm_lot", "bom_column_permissions", ["lot_id"])
    op.create_index("idx_bom_col_perm_dept", "bom_column_permissions", ["department_id"])


def downgrade() -> None:
    op.drop_index("idx_bom_col_perm_dept", table_name="bom_column_permissions")
    op.drop_index("idx_bom_col_perm_lot", table_name="bom_column_permissions")
    op.drop_table("bom_column_permissions")
    op.drop_column("bom_lots", "is_position")
