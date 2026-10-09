"""Единый регистр NCR: строки из Excel-журнала + связь с NCR в системе.

Revision ID: 0073_ncr_register_entries
Revises: 0072_redline_requests
Create Date: 2026-09-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0073_ncr_register_entries"
down_revision = "0072_redline_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ncr_register_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("year_yy", sa.String(length=2), nullable=False, server_default="26"),
        sa.Column("number", sa.String(length=16), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("product_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("part_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("serial_number", sa.Text(), nullable=False, server_default=""),
        sa.Column("nonconformity", sa.Text(), nullable=False, server_default=""),
        sa.Column("root_cause", sa.Text(), nullable=False, server_default=""),
        sa.Column("supplier_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("disposition", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("doc_number", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("register_status", sa.String(length=32), nullable=True),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("ncr_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("from_import", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["ncr_id"], ["ncr_reports.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("year_yy", "number", name="uq_ncr_register_number"),
        sa.UniqueConstraint("ncr_id", name="uq_ncr_register_ncr_id"),
    )
    op.create_index("idx_ncr_register_date", "ncr_register_entries", ["entry_date"])
    op.create_index("idx_ncr_register_status", "ncr_register_entries", ["register_status"])
    # Строки журнала подтянутся при первом открытии регистра (ensure_imported).


def downgrade() -> None:
    op.drop_index("idx_ncr_register_status", table_name="ncr_register_entries")
    op.drop_index("idx_ncr_register_date", table_name="ncr_register_entries")
    op.drop_table("ncr_register_entries")
