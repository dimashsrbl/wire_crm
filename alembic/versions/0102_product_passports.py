"""Паспорт изделия / Production Inspection & Release Record (ОТК).

Revision ID: 0102_product_passports
Revises: 0101_ic_register
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0102_product_passports"
down_revision = "0101_ic_register"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_passports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("product_name", sa.String(512), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("serial_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("work_order", sa.String(256), nullable=False, server_default=""),
        sa.Column("drawing_no", sa.String(256), nullable=False, server_default=""),
        sa.Column("drawing_rev", sa.String(64), nullable=False, server_default=""),
        sa.Column("inspection_date", sa.Date(), nullable=True),
        sa.Column("mk_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("mk_protocol", sa.String(128), nullable=False, server_default=""),
        sa.Column("visual_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("visual_protocol", sa.String(128), nullable=False, server_default=""),
        sa.Column("inprocess_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("inprocess_protocol", sa.String(128), nullable=False, server_default=""),
        sa.Column("final_status", sa.String(16), nullable=False, server_default=""),
        sa.Column("final_protocol", sa.String(128), nullable=False, server_default=""),
        sa.Column("signer_position", sa.String(256), nullable=False, server_default=""),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("number", name="uq_product_passport_number"),
    )
    op.create_index("idx_product_passports_status", "product_passports", ["status", "updated_at"])
    op.create_index("idx_product_passports_creator", "product_passports", ["creator_id"])


def downgrade() -> None:
    op.drop_index("idx_product_passports_creator", table_name="product_passports")
    op.drop_index("idx_product_passports_status", table_name="product_passports")
    op.drop_table("product_passports")
