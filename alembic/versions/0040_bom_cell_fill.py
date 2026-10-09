"""cell fill colors for bom sheet and matrix statuses

Revision ID: 0040_bom_cell_fill
Revises: 0039_bom_sheet_history
Create Date: 2026-08-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0040_bom_cell_fill"
down_revision = "0039_bom_sheet_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "bom_sheet_cells",
        sa.Column("fill", sa.String(length=16), nullable=False, server_default=""),
    )
    op.add_column(
        "bom_cell_statuses",
        sa.Column("fill", sa.String(length=16), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("bom_cell_statuses", "fill")
    op.drop_column("bom_sheet_cells", "fill")
