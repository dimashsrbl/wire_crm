"""Chat message file attachments."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision = "0031_chat_message_attachments"
down_revision = "0030_partners"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table("chat_message_attachments"):
        return
    op.create_table(
        "chat_message_attachments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "message_id",
            UUID(as_uuid=True),
            sa.ForeignKey("chat_messages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("uploaded_by_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "idx_chat_message_attachments_message",
        "chat_message_attachments",
        ["message_id", "created_at"],
    )


def downgrade() -> None:
    if not _has_table("chat_message_attachments"):
        return
    op.drop_index("idx_chat_message_attachments_message", table_name="chat_message_attachments")
    op.drop_table("chat_message_attachments")
