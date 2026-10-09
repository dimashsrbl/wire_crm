"""bom column view permissions (who can see a column)

Revision ID: 0041_bom_column_view_perms
Revises: 0040_bom_cell_fill
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0041_bom_column_view_perms"
down_revision = "0040_bom_cell_fill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bom_column_view_permissions",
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
        sa.UniqueConstraint("lot_id", "department_id", name="uq_bom_col_view_lot_dept"),
    )
    op.create_index("idx_bom_col_view_lot", "bom_column_view_permissions", ["lot_id"])
    op.create_index("idx_bom_col_view_dept", "bom_column_view_permissions", ["department_id"])


def downgrade() -> None:
    op.drop_index("idx_bom_col_view_dept", table_name="bom_column_view_permissions")
    op.drop_index("idx_bom_col_view_lot", table_name="bom_column_view_permissions")
    op.drop_table("bom_column_view_permissions")
