"""PR payment multi-file attachments."""

from alembic import op
import sqlalchemy as sa


revision = "0025_pr_payment_attachments"
down_revision = "0024_ncr_reports"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def _indexes(table_name: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {idx["name"] for idx in insp.get_indexes(table_name)}


def upgrade() -> None:
    if "pr_payment_attachments" not in _tables():
        op.create_table(
            "pr_payment_attachments",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("payment_id", sa.UUID(), nullable=False),
            sa.Column("kind", sa.String(length=32), nullable=False),
            sa.Column("path", sa.String(length=512), nullable=False),
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.ForeignKeyConstraint(["payment_id"], ["pr_payments.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    if "pr_payment_attachments" in _tables() and "idx_pr_payment_attachments_payment" not in _indexes("pr_payment_attachments"):
        op.create_index(
            "idx_pr_payment_attachments_payment",
            "pr_payment_attachments",
            ["payment_id", "kind", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    if "pr_payment_attachments" not in _tables():
        return
    if "idx_pr_payment_attachments_payment" in _indexes("pr_payment_attachments"):
        op.drop_index("idx_pr_payment_attachments_payment", table_name="pr_payment_attachments")
    op.drop_table("pr_payment_attachments")
