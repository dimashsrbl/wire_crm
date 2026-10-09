"""Add generic 'other' request type; hide legacy categories from new requests."""

from __future__ import annotations

import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = "0012_request_type_other"
down_revision = "0011_pr_workflow_v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    other_id = conn.execute(
        text("SELECT id FROM request_types WHERE code = 'other' LIMIT 1")
    ).scalar()
    if not other_id:
        other_id = uuid.uuid4()
        conn.execute(
            text(
                """
                INSERT INTO request_types (id, code, name, target_department_id, form_schema_json, schema_version, default_sla_hours, is_active)
                VALUES (:id, 'other', 'Другое', NULL, '{"fields": []}'::jsonb, 1, 24, true)
                """
            ),
            {"id": other_id},
        )
    conn.execute(
        text("UPDATE request_types SET is_active = false WHERE code <> 'other'")
    )
    conn.execute(
        text("UPDATE request_types SET is_active = true, name = 'Другое' WHERE code = 'other'")
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("UPDATE request_types SET is_active = true WHERE code <> 'other'"))
    conn.execute(text("DELETE FROM request_types WHERE code = 'other'"))
