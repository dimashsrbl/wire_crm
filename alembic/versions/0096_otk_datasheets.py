"""Библиотека даташитов ОТК: проекты и файлы.

Revision ID: 0096_otk_datasheets
Revises: 0095_wh_issue_soft_delete
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0096_otk_datasheets"
down_revision = "0095_wh_issue_soft_delete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "otk_datasheet_projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column(
            "created_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_otk_ds_projects_name", "otk_datasheet_projects", ["name"])

    op.create_table(
        "otk_datasheet_files",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("otk_datasheet_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("path", sa.String(512), nullable=False),
        sa.Column("original_name", sa.String(256), nullable=False, server_default=""),
        sa.Column(
            "uploaded_by_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column(
            "source_ack_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ack_sheets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "source_ack_file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ack_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_otk_ds_files_project", "otk_datasheet_files", ["project_id", "sort_order"])
    op.create_index("idx_otk_ds_files_ack", "otk_datasheet_files", ["source_ack_id"])


def downgrade() -> None:
    op.drop_index("idx_otk_ds_files_ack", table_name="otk_datasheet_files")
    op.drop_index("idx_otk_ds_files_project", table_name="otk_datasheet_files")
    op.drop_table("otk_datasheet_files")
    op.drop_index("idx_otk_ds_projects_name", table_name="otk_datasheet_projects")
    op.drop_table("otk_datasheet_projects")
