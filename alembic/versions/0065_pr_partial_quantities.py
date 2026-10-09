"""Partial quantities for PR payment and logistics."""

from alembic import op
import sqlalchemy as sa


revision = "0065_pr_partial_quantities"
down_revision = "0064_dr_workflow_v2"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if "pr_payment_lines" in sa.inspect(op.get_bind()).get_table_names():
        if "quantity" not in _columns("pr_payment_lines"):
            op.add_column(
                "pr_payment_lines",
                sa.Column("quantity", sa.Numeric(18, 4), nullable=True),
            )
            op.execute(
                """
                UPDATE pr_payment_lines pl
                SET quantity = NULLIF(TRIM(l.quantity), '')::numeric
                FROM purchase_requisition_lines l
                WHERE pl.line_id = l.id AND pl.quantity IS NULL
                  AND TRIM(l.quantity) ~ '^[0-9]+([.,][0-9]+)?$'
                """
            )

    line_cols = {
        "log_qty_in_transit": sa.Numeric(18, 4),
        "log_qty_cargo_pickup": sa.Numeric(18, 4),
        "log_qty_customs": sa.Numeric(18, 4),
        "log_qty_warehouse": sa.Numeric(18, 4),
    }
    if "purchase_requisition_lines" in sa.inspect(op.get_bind()).get_table_names():
        for name, coltype in line_cols.items():
            if name not in _columns("purchase_requisition_lines"):
                op.add_column(
                    "purchase_requisition_lines",
                    sa.Column(name, coltype, nullable=False, server_default="0"),
                )


def downgrade() -> None:
    if "purchase_requisition_lines" in sa.inspect(op.get_bind()).get_table_names():
        for name in ("log_qty_warehouse", "log_qty_customs", "log_qty_cargo_pickup", "log_qty_in_transit"):
            if name in _columns("purchase_requisition_lines"):
                op.drop_column("purchase_requisition_lines", name)
    if "pr_payment_lines" in sa.inspect(op.get_bind()).get_table_names():
        if "quantity" in _columns("pr_payment_lines"):
            op.drop_column("pr_payment_lines", "quantity")
