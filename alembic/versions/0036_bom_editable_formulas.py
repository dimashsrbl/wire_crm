"""BOM: формулы партий + ручные правки ячеек."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0036_bom_editable_formulas"
down_revision = "0035_bom_komplektaciya"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "bom_lots" in _tables():
        cols = _columns("bom_lots")
        if "base_lot_id" not in cols:
            op.add_column(
                "bom_lots",
                sa.Column(
                    "base_lot_id",
                    postgresql.UUID(as_uuid=True),
                    sa.ForeignKey("bom_lots.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
        if "calc_mode" not in cols:
            op.add_column(
                "bom_lots",
                sa.Column("calc_mode", sa.String(length=32), nullable=False, server_default="manual"),
            )
        if "reserve_ratio" not in cols:
            op.add_column(
                "bom_lots",
                sa.Column("reserve_ratio", sa.Numeric(12, 6), nullable=True),
            )

    if "bom_line_qtys" in _tables() and "is_manual" not in _columns("bom_line_qtys"):
        op.add_column(
            "bom_line_qtys",
            sa.Column("is_manual", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        )


def downgrade() -> None:
    if "bom_line_qtys" in _tables() and "is_manual" in _columns("bom_line_qtys"):
        op.drop_column("bom_line_qtys", "is_manual")
    if "bom_lots" in _tables():
        cols = _columns("bom_lots")
        for c in ("reserve_ratio", "calc_mode", "base_lot_id"):
            if c in cols:
                op.drop_column("bom_lots", c)
