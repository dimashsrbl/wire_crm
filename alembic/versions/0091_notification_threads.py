"""Группировка уведомлений по сущности (threads).

Revision ID: 0091_notification_threads
Revises: 0090_transfer_acts
"""

from __future__ import annotations

import json
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "0091_notification_threads"
down_revision = "0090_transfer_acts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.add_column(
        "notifications",
        sa.Column("events", sa.Text(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "notifications",
        sa.Column("event_count", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index(
        "idx_notifications_user_entity",
        "notifications",
        ["user_id", "entity_type", "entity_id", "is_read"],
    )

    # Инициализация events из title/body + слияние непрочитанных дубликатов одной сущности.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT id, user_id, type, title, body, entity_type, entity_id, is_read, created_at, updated_at
            FROM notifications
            ORDER BY created_at ASC
            """
        )
    ).mappings().all()

    # Seed events for every row from current title/body
    for r in rows:
        at = r["created_at"].isoformat() if r["created_at"] else None
        events = [{"at": at, "type": r["type"] or "", "title": r["title"] or "", "body": r["body"] or ""}]
        bind.execute(
            sa.text(
                "UPDATE notifications SET events = :events, event_count = 1, updated_at = COALESCE(created_at, NOW()) WHERE id = :id"
            ),
            {"events": json.dumps(events, ensure_ascii=False), "id": r["id"]},
        )

    # Merge unread duplicates: keep newest, fold older into it
    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if r["is_read"]:
            continue
        et = (r["entity_type"] or "").strip()
        eid = (r["entity_id"] or "").strip()
        if not et or not eid:
            continue
        groups[(str(r["user_id"]), et, eid)].append(r)

    for _key, items in groups.items():
        if len(items) < 2:
            continue
        # newest last after ASC sort → take last as keeper
        items_sorted = sorted(items, key=lambda x: x["created_at"] or x["updated_at"])
        keeper = items_sorted[-1]
        merged_events: list[dict] = []
        for r in items_sorted:
            at = r["created_at"].isoformat() if r["created_at"] else None
            merged_events.append(
                {"at": at, "type": r["type"] or "", "title": r["title"] or "", "body": r["body"] or ""}
            )
        # keep last ~30
        merged_events = merged_events[-30:]
        bind.execute(
            sa.text(
                """
                UPDATE notifications
                SET events = :events,
                    event_count = :cnt,
                    updated_at = COALESCE(:upd, NOW()),
                    type = :type,
                    title = :title,
                    body = :body
                WHERE id = :id
                """
            ),
            {
                "events": json.dumps(merged_events, ensure_ascii=False),
                "cnt": len(merged_events),
                "upd": keeper["created_at"],
                "type": keeper["type"],
                "title": keeper["title"],
                "body": keeper["body"] or "",
                "id": keeper["id"],
            },
        )
        for old in items_sorted[:-1]:
            bind.execute(sa.text("DELETE FROM notifications WHERE id = :id"), {"id": old["id"]})


def downgrade() -> None:
    op.drop_index("idx_notifications_user_entity", table_name="notifications")
    op.drop_column("notifications", "event_count")
    op.drop_column("notifications", "events")
    op.drop_column("notifications", "updated_at")
