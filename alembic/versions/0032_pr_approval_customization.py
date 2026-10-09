"""PR approval customization (remove PE/PM, add custom parallel approvers)."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

revision = "0032_pr_approval_customization"
down_revision = "0031_chat_message_attachments"
branch_labels = None
depends_on = None


def _cols(table: str) -> set[str]:
    return {c["name"] for c in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "purchase_requisitions" not in inspect(op.get_bind()).get_table_names():
        return
    if "approval_customization_json" in _cols("purchase_requisitions"):
        return
    op.add_column(
        "purchase_requisitions",
        sa.Column(
            "approval_customization_json",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    if "purchase_requisitions" not in inspect(op.get_bind()).get_table_names():
        return
    if "approval_customization_json" not in _cols("purchase_requisitions"):
        return
    op.drop_column("purchase_requisitions", "approval_customization_json")
