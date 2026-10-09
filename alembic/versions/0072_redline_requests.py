"""Red Line: технолог → ведущий конструктор → конфигуратор."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0072_redline_requests"
down_revision = "0071_ack_sheets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "redline_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("title", sa.String(512), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("drawing_type", sa.String(256), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("creator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("lead_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("configurator_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("pdf_path", sa.String(512), nullable=True),
        sa.Column("pdf_name", sa.String(256), nullable=True),
        sa.Column("creator_comment", sa.Text(), nullable=True),
        sa.Column("lead_comment", sa.Text(), nullable=True),
        sa.Column("revision_comment", sa.Text(), nullable=True),
        sa.Column("initiator_short_name", sa.String(128), nullable=False, server_default=""),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_rl_number"),
    )
    op.create_index("idx_rl_status", "redline_requests", ["status", "updated_at"])
    op.create_index("idx_rl_creator", "redline_requests", ["creator_id"])

    op.create_table(
        "redline_approvals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "redline_id",
            UUID(as_uuid=True),
            sa.ForeignKey("redline_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("redline_id", "role", name="uq_rl_approval_role"),
    )
    op.create_index("idx_rl_approvals_user", "redline_approvals", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_rl_approvals_user", table_name="redline_approvals")
    op.drop_table("redline_approvals")
    op.drop_index("idx_rl_creator", table_name="redline_requests")
    op.drop_index("idx_rl_status", table_name="redline_requests")
    op.drop_table("redline_requests")
