"""Entity-linked chat channels."""

from alembic import op
import sqlalchemy as sa


revision = "0026_chat_entity_channels"
down_revision = "0025_pr_payment_attachments"
branch_labels = None
depends_on = None


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table_name)}


def _indexes(table_name: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {idx["name"] for idx in insp.get_indexes(table_name)}


def upgrade() -> None:
    cols = _columns("chat_channels")
    if "entity_type" not in cols:
        op.add_column("chat_channels", sa.Column("entity_type", sa.String(length=32), nullable=True))
    if "entity_id" not in cols:
        op.add_column("chat_channels", sa.Column("entity_id", sa.UUID(), nullable=True))
    if "is_archived" not in cols:
        op.add_column(
            "chat_channels",
            sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
    if "idx_chat_channels_entity" not in _indexes("chat_channels"):
        op.create_index("idx_chat_channels_entity", "chat_channels", ["entity_type", "entity_id"], unique=False)


def downgrade() -> None:
    if "idx_chat_channels_entity" in _indexes("chat_channels"):
        op.drop_index("idx_chat_channels_entity", table_name="chat_channels")
    cols = _columns("chat_channels")
    if "is_archived" in cols:
        op.drop_column("chat_channels", "is_archived")
    if "entity_id" in cols:
        op.drop_column("chat_channels", "entity_id")
    if "entity_type" in cols:
        op.drop_column("chat_channels", "entity_type")
