"""Staff positions catalog linked to departments."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0010_staff_positions"
down_revision = "0009_approval_routes"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def _foreign_keys(table: str) -> set[str]:
    return {fk.get("name") for fk in inspect(op.get_bind()).get_foreign_keys(table) if fk.get("name")}


def upgrade() -> None:
    if "staff_positions" not in _tables():
        op.create_table(
            "staff_positions",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("title", sa.String(length=128), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("department_id", "title", name="uq_staff_positions_dept_title"),
        )
    if "staff_positions" in _tables() and "idx_staff_positions_department" not in _indexes("staff_positions"):
        op.create_index("idx_staff_positions_department", "staff_positions", ["department_id"])
    if "position_id" not in _columns("users"):
        op.add_column(
            "users",
            sa.Column("position_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
    if "fk_users_position_id_staff_positions" not in _foreign_keys("users"):
        op.create_foreign_key(
            "fk_users_position_id_staff_positions",
            "users",
            "staff_positions",
            ["position_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    op.drop_constraint("fk_users_position_id_staff_positions", "users", type_="foreignkey")
    op.drop_column("users", "position_id")
    op.drop_index("idx_staff_positions_department", table_name="staff_positions")
    op.drop_table("staff_positions")
