"""BOM комплектация: партии, поставщики, строки, статусы закупки."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0035_bom_komplektaciya"
down_revision = "0034_plan_and_request_checklist"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _tables()

    if "bom_lots" not in tables:
        op.create_table(
            "bom_lots",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("code", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("label", sa.String(length=256), nullable=False),
            sa.Column("platform", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("kits_qty", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_reserve", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_bom_lots_sort", "bom_lots", ["sort_order"])

    if "bom_suppliers" not in tables:
        op.create_table(
            "bom_suppliers",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("sheet_key", sa.String(length=128), nullable=False),
            sa.Column(
                "partner_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("partners.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("sheet_key", name="uq_bom_suppliers_sheet_key"),
        )
        op.create_index("idx_bom_suppliers_sort", "bom_suppliers", ["sort_order"])

    if "bom_lines" not in tables:
        op.create_table(
            "bom_lines",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "supplier_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("bom_suppliers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("description", sa.String(length=1024), nullable=False),
            sa.Column("part_number", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("supplier_part_number", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("alt_part_number", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("cost_code", sa.String(length=64), nullable=False, server_default=""),
            sa.Column("purchase_flag", sa.String(length=16), nullable=False, server_default=""),
            sa.Column("unit_price", sa.Numeric(18, 4), nullable=True),
            sa.Column("total_qty", sa.Numeric(18, 4), nullable=True),
            sa.Column("moq", sa.Numeric(18, 4), nullable=True),
            sa.Column("comments", sa.Text(), nullable=False, server_default=""),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_bom_lines_supplier", "bom_lines", ["supplier_id", "sort_order"])

    if "bom_line_qtys" not in tables:
        op.create_table(
            "bom_line_qtys",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "line_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("bom_lines.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "lot_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("bom_lots.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("qty", sa.Numeric(18, 4), nullable=False, server_default="0"),
            sa.UniqueConstraint("line_id", "lot_id", name="uq_bom_line_qty"),
        )
        op.create_index("idx_bom_line_qtys_lot", "bom_line_qtys", ["lot_id"])

    if "bom_cell_statuses" not in tables:
        op.create_table(
            "bom_cell_statuses",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "supplier_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("bom_suppliers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "lot_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("bom_lots.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status_text", sa.String(length=128), nullable=False, server_default=""),
            sa.Column("note", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("percent", sa.Integer(), nullable=True),
            sa.UniqueConstraint("supplier_id", "lot_id", name="uq_bom_cell_status"),
        )
        op.create_index("idx_bom_cell_statuses_supplier", "bom_cell_statuses", ["supplier_id"])


def downgrade() -> None:
    tables = _tables()
    for t in ("bom_cell_statuses", "bom_line_qtys", "bom_lines", "bom_suppliers", "bom_lots"):
        if t in tables:
            op.drop_table(t)
