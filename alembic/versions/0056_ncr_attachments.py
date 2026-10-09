"""NCR: multiple illustration attachments.

Revision ID: 0056_ncr_attachments
Revises: 0055_rw_cost_code
Create Date: 2026-08-12
"""

from __future__ import annotations

import uuid as _uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0056_ncr_attachments"
down_revision = "0055_rw_cost_code"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if "ncr_attachments" not in insp.get_table_names():
        op.create_table(
            "ncr_attachments",
            sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "ncr_id",
                UUID(as_uuid=True),
                sa.ForeignKey("ncr_reports.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("path", sa.String(length=512), nullable=False),
            sa.Column("original_name", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("caption", sa.String(length=512), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        )
        op.create_index("idx_ncr_attachments_ncr", "ncr_attachments", ["ncr_id", "sort_order"])

    # Migrate legacy single illustration into attachments (keep columns for URL compat).
    rows = conn.execute(
        sa.text(
            """
            SELECT id, illustration_path, illustration_name
            FROM ncr_reports
            WHERE illustration_path IS NOT NULL AND illustration_path <> ''
            """
        )
    ).fetchall()
    for row in rows:
        conn.execute(
            sa.text(
                """
                INSERT INTO ncr_attachments (id, ncr_id, sort_order, path, original_name, caption, created_at)
                SELECT CAST(:id AS uuid), CAST(:ncr_id AS uuid), 1,
                       CAST(:path AS varchar), CAST(:name AS varchar), '', now()
                WHERE NOT EXISTS (
                    SELECT 1 FROM ncr_attachments a
                    WHERE a.ncr_id = CAST(:ncr_id AS uuid) AND a.path = CAST(:path AS varchar)
                )
                """
            ),
            {
                "id": str(_uuid.uuid4()),
                "ncr_id": str(row[0]),
                "path": row[1],
                "name": row[2] or "",
            },
        )


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if "ncr_attachments" in insp.get_table_names():
        op.drop_index("idx_ncr_attachments_ncr", table_name="ncr_attachments")
        op.drop_table("ncr_attachments")
