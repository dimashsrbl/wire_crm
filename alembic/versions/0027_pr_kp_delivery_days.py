"""Срок доставки после оплаты — задаётся с КП на позицию PR."""

from alembic import op
import sqlalchemy as sa


revision = "0027_pr_kp_delivery_days"
down_revision = "0026_chat_entity_channels"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table_name)}


def upgrade() -> None:
    line_cols = _columns("purchase_requisition_lines")
    if "delivery_days_after_payment" not in line_cols:
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("delivery_days_after_payment", sa.Integer(), nullable=True),
        )
    offer_line_cols = _columns("pr_kp_offer_lines")
    if "delivery_days_after_payment" not in offer_line_cols:
        op.add_column(
            "pr_kp_offer_lines",
            sa.Column("delivery_days_after_payment", sa.Integer(), nullable=True),
        )


def downgrade() -> None:
    if "delivery_days_after_payment" in _columns("pr_kp_offer_lines"):
        op.drop_column("pr_kp_offer_lines", "delivery_days_after_payment")
    if "delivery_days_after_payment" in _columns("purchase_requisition_lines"):
        op.drop_column("purchase_requisition_lines", "delivery_days_after_payment")
