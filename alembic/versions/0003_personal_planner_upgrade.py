"""Personal planner upgrade: categories, priorities, subtasks, reminders, recurrence."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0003_personal_planner_upgrade"
down_revision = "0002_backend_completion"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _table_exists(table: str) -> bool:
    return table in inspect(op.get_bind()).get_table_names()


def _add_if_missing(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def upgrade() -> None:
    if not _table_exists("personal_task_categories"):
        op.create_table(
            "personal_task_categories",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("name", sa.String(length=64), nullable=False),
            sa.Column("color", sa.String(length=16), nullable=False, server_default="blue"),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
        op.create_index("idx_personal_task_categories_user", "personal_task_categories", ["user_id"])
        op.create_index(
            "uq_personal_task_category_name",
            "personal_task_categories",
            ["user_id", "name"],
            unique=True,
        )

    if not _table_exists("personal_tasks"):
        op.create_table(
            "personal_tasks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("kind", sa.String(length=16), nullable=False, server_default="task"),
            sa.Column("title", sa.String(length=512), nullable=False),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
            sa.Column("is_done", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reminder_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("recurrence", sa.String(length=16), nullable=False, server_default="none"),
            sa.Column("color", sa.String(length=16), nullable=False, server_default="blue"),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    else:
        _add_if_missing("personal_tasks", sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True))
        _add_if_missing(
            "personal_tasks",
            sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        _add_if_missing(
            "personal_tasks",
            sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
        )
        _add_if_missing("personal_tasks", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))
        _add_if_missing("personal_tasks", sa.Column("reminder_at", sa.DateTime(timezone=True), nullable=True))
        _add_if_missing("personal_tasks", sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True))
        _add_if_missing(
            "personal_tasks",
            sa.Column("recurrence", sa.String(length=16), nullable=False, server_default="none"),
        )

        op.execute(
            """
            UPDATE personal_tasks
            SET color = CASE color
                WHEN 'yellow' THEN 'amber'
                WHEN 'red' THEN 'rose'
                WHEN 'purple' THEN 'rose'
                WHEN 'gray' THEN 'slate'
                ELSE color
            END
            """
        )

    foreign_keys = inspect(op.get_bind()).get_foreign_keys("personal_tasks") if _table_exists("personal_tasks") else []
    fk_names = {tuple(fk.get("constrained_columns") or []): fk.get("name") for fk in foreign_keys}
    if ("parent_id",) not in fk_names and _table_exists("personal_tasks"):
        op.create_foreign_key(
            "fk_personal_tasks_parent",
            "personal_tasks",
            "personal_tasks",
            ["parent_id"],
            ["id"],
            ondelete="CASCADE",
        )
    if ("category_id",) not in fk_names and _table_exists("personal_tasks") and _table_exists("personal_task_categories"):
        op.create_foreign_key(
            "fk_personal_tasks_category",
            "personal_tasks",
            "personal_task_categories",
            ["category_id"],
            ["id"],
            ondelete="SET NULL",
        )

    indexes = {idx["name"] for idx in inspect(op.get_bind()).get_indexes("personal_tasks")} if _table_exists("personal_tasks") else set()
    if "idx_personal_tasks_user_reminder" not in indexes and _table_exists("personal_tasks"):
        op.create_index("idx_personal_tasks_user_reminder", "personal_tasks", ["user_id", "reminder_at"])
    if "idx_personal_tasks_parent" not in indexes and _table_exists("personal_tasks"):
        op.create_index("idx_personal_tasks_parent", "personal_tasks", ["parent_id"])
    if "idx_personal_tasks_category" not in indexes and _table_exists("personal_tasks"):
        op.create_index("idx_personal_tasks_category", "personal_tasks", ["category_id"])


def downgrade() -> None:
    if _table_exists("personal_tasks"):
        for name in (
            "idx_personal_tasks_category",
            "idx_personal_tasks_parent",
            "idx_personal_tasks_user_reminder",
        ):
            indexes = {idx["name"] for idx in inspect(op.get_bind()).get_indexes("personal_tasks")}
            if name in indexes:
                op.drop_index(name, table_name="personal_tasks")
        for fk in ("fk_personal_tasks_category", "fk_personal_tasks_parent"):
            foreign_keys = inspect(op.get_bind()).get_foreign_keys("personal_tasks")
            if any(item.get("name") == fk for item in foreign_keys):
                op.drop_constraint(fk, "personal_tasks", type_="foreignkey")
        for col in (
            "recurrence",
            "reminder_sent_at",
            "reminder_at",
            "completed_at",
            "priority",
            "category_id",
            "parent_id",
        ):
            if col in _columns("personal_tasks"):
                op.drop_column("personal_tasks", col)
    if _table_exists("personal_task_categories"):
        op.drop_index("uq_personal_task_category_name", table_name="personal_task_categories")
        op.drop_index("idx_personal_task_categories_user", table_name="personal_task_categories")
        op.drop_table("personal_task_categories")
