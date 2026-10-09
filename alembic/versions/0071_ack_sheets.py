"""Лист ознакомления с приказом (офис-менеджер)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0071_ack_sheets"
down_revision = "0070_dr_responsible_edit_request"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ack_sheets",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("order_number", sa.String(128), nullable=False, server_default=""),
        sa.Column("order_date", sa.Date(), nullable=True),
        sa.Column("body_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("order_file_path", sa.String(512), nullable=True),
        sa.Column("order_file_name", sa.String(256), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_ack_number"),
    )
    op.create_index("idx_ack_status", "ack_sheets", ["status", "updated_at"])
    op.create_index("idx_ack_creator", "ack_sheets", ["creator_id"])

    op.create_table(
        "ack_signers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "sheet_id",
            UUID(as_uuid=True),
            sa.ForeignKey("ack_sheets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("job_title", sa.String(256), nullable=False, server_default=""),
        sa.Column("short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("sheet_id", "user_id", name="uq_ack_signer_user"),
    )
    op.create_index("idx_ack_signers_sheet", "ack_signers", ["sheet_id", "sort_order"])
    op.create_index("idx_ack_signers_user", "ack_signers", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_ack_signers_user", table_name="ack_signers")
    op.drop_index("idx_ack_signers_sheet", table_name="ack_signers")
    op.drop_table("ack_signers")
    op.drop_index("idx_ack_creator", table_name="ack_sheets")
    op.drop_index("idx_ack_status", table_name="ack_sheets")
    op.drop_table("ack_sheets")
