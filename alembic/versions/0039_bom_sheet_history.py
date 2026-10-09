"""bom sheet change history for wow audit trail

Revision ID: 0039_bom_sheet_history
Revises: 0038_bom_sheet_grid
Create Date: 2026-08-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0039_bom_sheet_history"
down_revision = "0038_bom_sheet_grid"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bom_sheet_history",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "supplier_id",
            UUID(as_uuid=True),
            sa.ForeignKey("bom_suppliers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "actor_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_login", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("actor_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("cell_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("changes_json", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "idx_bom_sheet_history_supplier_created",
        "bom_sheet_history",
        ["supplier_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_bom_sheet_history_supplier_created", table_name="bom_sheet_history")
    op.drop_table("bom_sheet_history")
