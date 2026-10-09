"""PR change requests for admin approval."""

from alembic import op
import sqlalchemy as sa


revision = "0059_pr_change_requests"
down_revision = "0058_project_name_len"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def upgrade() -> None:
    if "pr_change_requests" in _tables():
        return
    op.create_table(
        "pr_change_requests",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("requisition_id", sa.UUID(), nullable=False),
        sa.Column("requester_id", sa.UUID(), nullable=False),
        sa.Column("change_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.UUID(), nullable=True),
        sa.Column("from_value", sa.Text(), nullable=True),
        sa.Column("to_value", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("new_file_path", sa.String(length=512), nullable=True),
        sa.Column("new_file_name", sa.String(length=256), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("decided_by_id", sa.UUID(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
        sa.ForeignKeyConstraint(["requisition_id"], ["purchase_requisitions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["decided_by_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_pr_change_requests_pr",
        "pr_change_requests",
        ["requisition_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_pr_change_requests_status",
        "pr_change_requests",
        ["status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    if "pr_change_requests" not in _tables():
        return
    op.drop_index("idx_pr_change_requests_status", table_name="pr_change_requests")
    op.drop_index("idx_pr_change_requests_pr", table_name="pr_change_requests")
    op.drop_table("pr_change_requests")
