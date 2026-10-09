"""Document edit requests for admin approval (DR, NCR, DWG, RW)."""

from alembic import op
import sqlalchemy as sa


revision = "0063_document_edit_requests"
down_revision = "0062_ncr_register_seq"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if "document_edit_requests" not in _tables():
        op.create_table(
            "document_edit_requests",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("entity_type", sa.String(length=16), nullable=False),
            sa.Column("entity_id", sa.String(length=64), nullable=False),
            sa.Column("entity_label", sa.String(length=256), nullable=True),
            sa.Column("requester_id", sa.UUID(), nullable=False),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
            sa.Column("previous_status", sa.String(length=32), nullable=True),
            sa.Column("decided_by_id", sa.UUID(), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("decision_comment", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.ForeignKeyConstraint(["requester_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "idx_doc_edit_req_entity",
            "document_edit_requests",
            ["entity_type", "entity_id", "status"],
            unique=False,
        )
        op.create_index(
            "idx_doc_edit_req_status",
            "document_edit_requests",
            ["status", "created_at"],
            unique=False,
        )

    if "ncr_reports" in _tables() and "initiator_edit_unlocked_at" not in _columns("ncr_reports"):
        op.add_column(
            "ncr_reports",
            sa.Column("initiator_edit_unlocked_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    if "ncr_reports" in _tables() and "initiator_edit_unlocked_at" in _columns("ncr_reports"):
        op.drop_column("ncr_reports", "initiator_edit_unlocked_at")
    if "document_edit_requests" in _tables():
        op.drop_index("idx_doc_edit_req_status", table_name="document_edit_requests")
        op.drop_index("idx_doc_edit_req_entity", table_name="document_edit_requests")
        op.drop_table("document_edit_requests")
