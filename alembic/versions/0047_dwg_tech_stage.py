"""DWG: add technologist stage + comment.

Revision ID: 0047_dwg_tech_stage
Revises: 0046_drawing_requests
Create Date: 2026-08-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0047_dwg_tech_stage"
down_revision = "0046_drawing_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "drawing_requests",
        sa.Column("tech_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column("drawing_requests", sa.Column("tech_comment", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("drawing_requests", "tech_comment")
    op.drop_column("drawing_requests", "tech_id")
