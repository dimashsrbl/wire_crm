"""Справочник товаров и поставщиков, остатки склада.

Revision ID: 0098_stock_catalog
Revises: 0097_incoming_checks
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0098_stock_catalog"
down_revision = "0097_incoming_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalog_suppliers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("name_key", sa.String(256), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name_key", name="uq_catalog_supplier_name_key"),
    )
    op.create_table(
        "catalog_goods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(1024), nullable=False),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("part_key", sa.String(256), nullable=False, server_default=""),
        sa.Column("name_key", sa.String(1024), nullable=False, server_default=""),
        sa.Column("unit_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_catalog_goods_name", "catalog_goods", ["name_key"])
    op.create_index(
        "uq_catalog_goods_part",
        "catalog_goods",
        ["part_key"],
        unique=True,
        postgresql_where=sa.text("part_key <> ''"),
    )
    op.create_index(
        "uq_catalog_goods_name_unit",
        "catalog_goods",
        ["name_key", "unit_key"],
        unique=True,
        postgresql_where=sa.text("part_key = ''"),
    )
    op.create_table(
        "stock_piles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("good_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalog_goods.id"), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalog_suppliers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("supplier_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("free_qty", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("hold_qty", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("issued_qty", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("good_id", "supplier_key", name="uq_stock_pile_good_supplier"),
    )
    op.create_index("idx_stock_piles_good", "stock_piles", ["good_id"])
    op.create_table(
        "stock_moves",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("pile_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("stock_piles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("qty", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("source_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_number", sa.String(64), nullable=False, server_default=""),
        sa.Column("project", sa.String(256), nullable=False, server_default=""),
        sa.Column("note", sa.String(512), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_stock_moves_pile", "stock_moves", ["pile_id", "created_at"])
    op.create_index("idx_stock_moves_source", "stock_moves", ["source_type", "source_id"])
    op.create_index(
        "uq_stock_move_receipt",
        "stock_moves",
        ["source_type", "source_id", "kind"],
        unique=True,
        postgresql_where=sa.text("kind IN ('receipt_free', 'receipt_hold')"),
    )
    op.add_column(
        "incoming_checks",
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalog_suppliers.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "incoming_check_lines",
        sa.Column("good_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalog_goods.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "transfer_act_lines",
        sa.Column("good_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("catalog_goods.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column(
        "wh_issue_log",
        sa.Column("stock_pile_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("stock_piles.id", ondelete="SET NULL"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("wh_issue_log", "stock_pile_id")
    op.drop_column("transfer_act_lines", "good_id")
    op.drop_column("incoming_check_lines", "good_id")
    op.drop_column("incoming_checks", "supplier_id")
    op.drop_index("uq_stock_move_receipt", table_name="stock_moves")
    op.drop_index("idx_stock_moves_source", table_name="stock_moves")
    op.drop_index("idx_stock_moves_pile", table_name="stock_moves")
    op.drop_table("stock_moves")
    op.drop_index("idx_stock_piles_good", table_name="stock_piles")
    op.drop_table("stock_piles")
    op.drop_index("uq_catalog_goods_name_unit", table_name="catalog_goods")
    op.drop_index("uq_catalog_goods_part", table_name="catalog_goods")
    op.drop_index("idx_catalog_goods_name", table_name="catalog_goods")
    op.drop_table("catalog_goods")
    op.drop_table("catalog_suppliers")
