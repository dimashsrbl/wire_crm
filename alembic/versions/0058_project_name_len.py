"""Widen project_name for multi-project labels (RW/MR/DR).

Revision ID: 0058_project_name_len
Revises: 0057_tech_projects
Create Date: 2026-08-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0058_project_name_len"
down_revision = "0057_tech_projects"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("rework_requests", "project_name", existing_type=sa.String(length=256), type_=sa.String(length=512), existing_nullable=False)
    op.alter_column("mr_requests", "project_name", existing_type=sa.String(length=256), type_=sa.String(length=512), existing_nullable=False)
    op.alter_column("dr_requests", "project_name", existing_type=sa.String(length=256), type_=sa.String(length=512), existing_nullable=False)


def downgrade() -> None:
    op.alter_column("rework_requests", "project_name", existing_type=sa.String(length=512), type_=sa.String(length=256), existing_nullable=False)
    op.alter_column("mr_requests", "project_name", existing_type=sa.String(length=512), type_=sa.String(length=256), existing_nullable=False)
    op.alter_column("dr_requests", "project_name", existing_type=sa.String(length=512), type_=sa.String(length=256), existing_nullable=False)
