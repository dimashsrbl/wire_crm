"""Projects module: projects, members, departments, phases, tasks, activity."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0004_projects_module"
down_revision = "0003_personal_planner_upgrade"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def _create_index_if_missing(name: str, table: str, columns: list[str], *, unique: bool = False) -> None:
    if name not in _indexes(table):
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    tables = _tables()

    if "project_number_seq" not in tables:
        op.create_table(
            "project_number_seq",
            sa.Column("year", sa.Integer(), primary_key=True),
            sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
        )
    if "projects" not in tables:
        op.create_table(
            "projects",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("code", sa.String(length=32), nullable=False, unique=True),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("type", sa.String(length=32), nullable=False, server_default="department"),
            sa.Column("visibility", sa.String(length=32), nullable=False, server_default="department"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
            sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
            sa.Column("owner_department_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id"), nullable=False),
            sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("product_code", sa.String(length=64), nullable=True),
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("color", sa.String(length=16), nullable=False, server_default="blue"),
            sa.Column("icon", sa.String(length=32), nullable=True),
            sa.Column("settings", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    if "projects" in _tables():
        _create_index_if_missing("idx_projects_status", "projects", ["status"])
        _create_index_if_missing("idx_projects_owner_dept", "projects", ["owner_department_id", "status"])
        _create_index_if_missing("idx_projects_owner_user", "projects", ["owner_user_id"])
        _create_index_if_missing("ix_projects_code", "projects", ["code"], unique=True)

    if "project_departments" not in _tables():
        op.create_table(
            "project_departments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("department_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id"), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False, server_default="contributor"),
            sa.Column("coordinator_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "department_id"),
        )
    if "project_members" not in _tables():
        op.create_table(
            "project_members",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False, server_default="member"),
            sa.Column("department_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id"), nullable=True),
            sa.Column("workload_percent", sa.Integer(), nullable=True),
            sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "user_id"),
        )
    if "project_phases" not in _tables():
        op.create_table(
            "project_phases",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("parent_phase_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="planned"),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("weight", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("blocked_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    if "project_phases" in _tables():
        _create_index_if_missing("idx_project_phases_project", "project_phases", ["project_id", "sort_order"])

    if "project_tasks" not in _tables():
        op.create_table(
            "project_tasks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("phase_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_phases.id", ondelete="SET NULL"), nullable=True),
            sa.Column("parent_task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_tasks.id", ondelete="CASCADE"), nullable=True),
            sa.Column("title", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="backlog"),
            sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
            sa.Column("assignee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("reporter_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("checklist", postgresql.JSONB(), nullable=False, server_default="[]"),
            sa.Column("linked_request_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("requests.id", ondelete="SET NULL"), nullable=True),
            sa.Column("blocked_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    if "project_tasks" in _tables():
        _create_index_if_missing("idx_project_tasks_project", "project_tasks", ["project_id", "status"])
        _create_index_if_missing("idx_project_tasks_assignee", "project_tasks", ["assignee_id", "status"])

    if "project_comments" not in _tables():
        op.create_table(
            "project_comments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("author_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    if "project_activities" not in _tables():
        op.create_table(
            "project_activities",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("meta_json", postgresql.JSONB(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )
    if "project_activities" in _tables():
        _create_index_if_missing("idx_project_activities_project", "project_activities", ["project_id", "created_at"])

    if "project_status_history" not in _tables():
        op.create_table(
            "project_status_history",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("from_status", sa.String(length=32), nullable=True),
            sa.Column("to_status", sa.String(length=32), nullable=False),
            sa.Column("actor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        )

    if "requests" in _tables():
        request_columns = _columns("requests")
        if "project_id" not in request_columns:
            op.add_column(
                "requests",
                sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
            )
        if "project_task_id" not in request_columns:
            op.add_column(
                "requests",
                sa.Column("project_task_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_tasks.id", ondelete="SET NULL"), nullable=True),
            )


def downgrade() -> None:
    op.drop_column("requests", "project_task_id")
    op.drop_column("requests", "project_id")
    op.drop_table("project_status_history")
    op.drop_index("idx_project_activities_project", table_name="project_activities")
    op.drop_table("project_activities")
    op.drop_table("project_comments")
    op.drop_index("idx_project_tasks_assignee", table_name="project_tasks")
    op.drop_index("idx_project_tasks_project", table_name="project_tasks")
    op.drop_table("project_tasks")
    op.drop_index("idx_project_phases_project", table_name="project_phases")
    op.drop_table("project_phases")
    op.drop_table("project_members")
    op.drop_table("project_departments")
    op.drop_index("ix_projects_code", table_name="projects")
    op.drop_index("idx_projects_owner_user", table_name="projects")
    op.drop_index("idx_projects_owner_dept", table_name="projects")
    op.drop_index("idx_projects_status", table_name="projects")
    op.drop_table("projects")
    op.drop_table("project_number_seq")
