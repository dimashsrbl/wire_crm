"""Регистр входного контроля ОТК (журнал + строки из системы).

Revision ID: 0101_ic_register
Revises: 0100_ta_serial_text
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0101_ic_register"
down_revision = "0100_ta_serial_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incoming_check_register_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("seq_no", sa.Integer(), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("supplier_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("invoice_no", sa.String(256), nullable=False, server_default=""),
        sa.Column("part_name", sa.Text(), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("drawing_spec", sa.Text(), nullable=False, server_default=""),
        sa.Column("reject_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("ncr_refs", sa.Text(), nullable=False, server_default=""),
        sa.Column("invoice_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("actual_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("transfer_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("hold_qty", sa.String(64), nullable=False, server_default=""),
        sa.Column("has_certificate", sa.String(64), nullable=False, server_default=""),
        sa.Column("project", sa.String(256), nullable=False, server_default=""),
        sa.Column("inspector_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("register_status", sa.String(64), nullable=False, server_default=""),
        sa.Column("transfer_sheet_no", sa.String(128), nullable=False, server_default=""),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("from_import", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.Column(
            "incoming_check_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("incoming_checks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "incoming_check_line_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("incoming_check_lines.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("incoming_check_line_id", name="uq_ic_register_line"),
    )
    op.create_index("idx_ic_register_seq", "incoming_check_register_entries", ["seq_no"])
    op.create_index("idx_ic_register_date", "incoming_check_register_entries", ["entry_date"])
    op.create_index("idx_ic_register_status", "incoming_check_register_entries", ["register_status"])
    op.create_index("idx_ic_register_import_row", "incoming_check_register_entries", ["from_import", "source_row"])


def downgrade() -> None:
    op.drop_index("idx_ic_register_import_row", table_name="incoming_check_register_entries")
    op.drop_index("idx_ic_register_status", table_name="incoming_check_register_entries")
    op.drop_index("idx_ic_register_date", table_name="incoming_check_register_entries")
    op.drop_index("idx_ic_register_seq", table_name="incoming_check_register_entries")
    op.drop_table("incoming_check_register_entries")
