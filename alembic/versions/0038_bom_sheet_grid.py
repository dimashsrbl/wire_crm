"""bom sheet cells + lot sheet_col_index

Revision ID: 0038_bom_sheet_grid
Revises: 0037_bom_column_freedom
Create Date: 2026-08-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0038_bom_sheet_grid"
down_revision = "0037_bom_column_freedom"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "bom_lots",
        sa.Column("sheet_col_index", sa.Integer(), nullable=True),
    )
    op.create_table(
        "bom_sheet_cells",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "supplier_id",
            UUID(as_uuid=True),
            sa.ForeignKey("bom_suppliers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("col_index", sa.Integer(), nullable=False),
        sa.Column("raw", sa.Text(), nullable=False, server_default=""),
        sa.Column("display", sa.Text(), nullable=False, server_default=""),
        sa.UniqueConstraint("supplier_id", "row_index", "col_index", name="uq_bom_sheet_cell"),
    )
    op.create_index("idx_bom_sheet_cells_supplier", "bom_sheet_cells", ["supplier_id"])


def downgrade() -> None:
    op.drop_index("idx_bom_sheet_cells_supplier", table_name="bom_sheet_cells")
    op.drop_table("bom_sheet_cells")
    op.drop_column("bom_lots", "sheet_col_index")
