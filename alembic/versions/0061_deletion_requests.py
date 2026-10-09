"""Document deletion requests for admin approval."""

from alembic import op
import sqlalchemy as sa


revision = "0061_deletion_requests"
down_revision = "0060_planner_sharing"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def upgrade() -> None:
    if "document_deletion_requests" in _tables():
        return
    op.create_table(
        "document_deletion_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("entity_type", sa.String(length=16), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("entity_label", sa.String(length=256), nullable=True),
        sa.Column("requester_id", sa.UUID(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("decided_by_id", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_doc_del_req_entity",
        "document_deletion_requests",
        ["entity_type", "entity_id", "status"],
        unique=False,
    )
    op.create_index(
        "idx_doc_del_req_status",
        "document_deletion_requests",
        ["status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    if "document_deletion_requests" not in _tables():
        return
    op.drop_index("idx_doc_del_req_status", table_name="document_deletion_requests")
    op.drop_index("idx_doc_del_req_entity", table_name="document_deletion_requests")
    op.drop_table("document_deletion_requests")
