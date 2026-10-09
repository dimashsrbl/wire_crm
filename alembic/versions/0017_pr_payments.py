"""Add PR payments (платёжки закупщика → главбух) + per-line procurement comment."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0017_pr_payments"
down_revision = "0016_pr_url_urgency_attachments"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def _has_table(table: str) -> bool:
    return table in set(inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "procurement_comment"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("procurement_comment", sa.Text(), nullable=True),
        )

    if not _has_table("pr_payments"):
        op.create_table(
            "pr_payments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "requisition_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("purchase_requisitions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "created_by_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id"),
                nullable=False,
            ),
            sa.Column(
                "accountant_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("users.id"),
                nullable=True,
            ),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="sent"),
            sa.Column("payment_path", sa.String(length=512), nullable=False),
            sa.Column("payment_name", sa.String(length=256), nullable=False),
            sa.Column("contract_path", sa.String(length=512), nullable=True),
            sa.Column("contract_name", sa.String(length=256), nullable=True),
            sa.Column("receipt_path", sa.String(length=512), nullable=True),
            sa.Column("receipt_name", sa.String(length=256), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("receipt_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("idx_pr_payments_pr", "pr_payments", ["requisition_id", "created_at"])

    if not _has_table("pr_payment_lines"):
        op.create_table(
            "pr_payment_lines",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "payment_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("pr_payments.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "line_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("purchase_requisition_lines.id", ondelete="CASCADE"),
                nullable=False,
            ),
        )
        op.create_index("idx_pr_payment_lines_payment", "pr_payment_lines", ["payment_id"])


def downgrade() -> None:
    if _has_table("pr_payment_lines"):
        op.drop_index("idx_pr_payment_lines_payment", table_name="pr_payment_lines")
        op.drop_table("pr_payment_lines")
    if _has_table("pr_payments"):
        op.drop_index("idx_pr_payments_pr", table_name="pr_payments")
        op.drop_table("pr_payments")
    if _has_column("purchase_requisition_lines", "procurement_comment"):
        op.drop_column("purchase_requisition_lines", "procurement_comment")
