# -*- coding: utf-8 -*-
"""Delete PRs imported from Register Excel (from_register_import=true). Keep CRM-created PRs."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

eng = create_engine(os.environ["WIRETECH_DATABASE_URL"])


def main() -> None:
    with eng.begin() as c:
        ids = [
            r[0]
            for r in c.execute(
                text("SELECT id FROM purchase_requisitions WHERE from_register_import IS TRUE")
            ).fetchall()
        ]
        keep = c.execute(
            text(
                "SELECT count(*) FROM purchase_requisitions WHERE coalesce(from_register_import, false) IS FALSE"
            )
        ).scalar()
        print(f"delete={len(ids)} keep_crm={keep}")
        if not ids:
            print("nothing to delete")
            return

        # Children referencing requisition_id
        child_tables = [
            r[0]
            for r in c.execute(
                text(
                    """
                    SELECT DISTINCT kcu.table_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                      ON tc.constraint_name = kcu.constraint_name
                     AND tc.table_schema = kcu.table_schema
                    JOIN information_schema.constraint_column_usage ccu
                      ON ccu.constraint_name = tc.constraint_name
                     AND ccu.table_schema = tc.table_schema
                    WHERE tc.constraint_type = 'FOREIGN KEY'
                      AND ccu.table_name = 'purchase_requisitions'
                      AND kcu.column_name = 'requisition_id'
                      AND tc.table_schema = 'public'
                    """
                )
            ).fetchall()
        ]
        print("child_tables", child_tables)

        # Approvals (document_id, no FK cascade to PR)
        c.execute(
            text(
                """
                DELETE FROM approval_task_attachments
                WHERE task_id IN (
                  SELECT t.id
                  FROM approval_tasks t
                  JOIN approval_instances i ON i.id = t.instance_id
                  WHERE i.document_type = 'pr' AND i.document_id = ANY(:ids)
                )
                """
            ),
            {"ids": ids},
        )
        c.execute(
            text(
                """
                DELETE FROM approval_tasks
                WHERE instance_id IN (
                  SELECT id FROM approval_instances
                  WHERE document_type = 'pr' AND document_id = ANY(:ids)
                )
                """
            ),
            {"ids": ids},
        )
        c.execute(
            text(
                "DELETE FROM approval_instances WHERE document_type = 'pr' AND document_id = ANY(:ids)"
            ),
            {"ids": ids},
        )

        # Notifications if present
        notif_exists = c.execute(
            text("SELECT to_regclass('public.notifications') IS NOT NULL")
        ).scalar()
        if notif_exists:
            c.execute(
                text(
                    """
                    DELETE FROM notifications
                    WHERE entity_type = 'pr'
                      AND entity_id = ANY(:ids_txt)
                    """
                ),
                {"ids_txt": [str(i) for i in ids]},
            )

        # Explicit child deletes for tables without ON DELETE CASCADE (if any)
        for table in child_tables:
            c.execute(
                text(f"DELETE FROM {table} WHERE requisition_id = ANY(:ids)"),
                {"ids": ids},
            )

        deleted = c.execute(
            text("DELETE FROM purchase_requisitions WHERE id = ANY(:ids)"),
            {"ids": ids},
        ).rowcount
        left = c.execute(text("SELECT count(*) FROM purchase_requisitions")).scalar()
        print(f"deleted={deleted} remaining={left}")


if __name__ == "__main__":
    main()
