"""ЗР КТД: запрос ответственного на редактирование PDF — согласование ведущим конструктором."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0070_dr_responsible_edit_request"
down_revision = "0069_ts_chat_workflow"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "dr_requests" in _tables() and "responsible_edit_unlocked_at" not in _columns("dr_requests"):
        op.add_column(
            "dr_requests",
            sa.Column("responsible_edit_unlocked_at", sa.DateTime(timezone=True), nullable=True),
        )
    if "document_edit_requests" in _tables() and "assigned_approver_id" not in _columns(
        "document_edit_requests"
    ):
        op.add_column(
            "document_edit_requests",
            sa.Column("assigned_approver_id", sa.UUID(), nullable=True),
        )
        op.create_foreign_key(
            "fk_doc_edit_req_assigned_approver",
            "document_edit_requests",
            "users",
            ["assigned_approver_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    if "document_edit_requests" in _tables() and "assigned_approver_id" in _columns(
        "document_edit_requests"
    ):
        op.drop_constraint("fk_doc_edit_req_assigned_approver", "document_edit_requests", type_="foreignkey")
        op.drop_column("document_edit_requests", "assigned_approver_id")
    if "dr_requests" in _tables() and "responsible_edit_unlocked_at" in _columns("dr_requests"):
        op.drop_column("dr_requests", "responsible_edit_unlocked_at")
