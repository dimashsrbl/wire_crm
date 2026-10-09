"""Per-line KP offers (file and/or URL) + line.kp_status."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision = "0021_pr_kp_offers"
down_revision = "0020_project_comment_attachments"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisition_lines", "kp_status"):
        op.add_column(
            "purchase_requisition_lines",
            sa.Column("kp_status", sa.String(16), nullable=True),
        )
    if not _has_table("pr_kp_offers"):
        op.create_table(
            "pr_kp_offers",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "requisition_id",
                UUID(as_uuid=True),
                sa.ForeignKey("purchase_requisitions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("created_by_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("kp_url", sa.String(1024), nullable=True),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="sent"),
            sa.Column("decided_by_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decision_comment", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_pr_kp_offers_pr", "pr_kp_offers", ["requisition_id", "created_at"])
    if not _has_table("pr_kp_offer_lines"):
        op.create_table(
            "pr_kp_offer_lines",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "offer_id",
                UUID(as_uuid=True),
                sa.ForeignKey("pr_kp_offers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "line_id",
                UUID(as_uuid=True),
                sa.ForeignKey("purchase_requisition_lines.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.UniqueConstraint("offer_id", "line_id"),
        )
    if not _has_table("pr_kp_offer_attachments"):
        op.create_table(
            "pr_kp_offer_attachments",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "offer_id",
                UUID(as_uuid=True),
                sa.ForeignKey("pr_kp_offers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("path", sa.String(512), nullable=False),
            sa.Column("name", sa.String(256), nullable=False),
            sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index(
            "idx_pr_kp_offer_attachments_offer",
            "pr_kp_offer_attachments",
            ["offer_id", "created_at"],
        )


def downgrade() -> None:
    if _has_table("pr_kp_offer_attachments"):
        op.drop_index("idx_pr_kp_offer_attachments_offer", table_name="pr_kp_offer_attachments")
        op.drop_table("pr_kp_offer_attachments")
    if _has_table("pr_kp_offer_lines"):
        op.drop_table("pr_kp_offer_lines")
    if _has_table("pr_kp_offers"):
        op.drop_index("idx_pr_kp_offers_pr", table_name="pr_kp_offers")
        op.drop_table("pr_kp_offers")
    if _has_column("purchase_requisition_lines", "kp_status"):
        op.drop_column("purchase_requisition_lines", "kp_status")
