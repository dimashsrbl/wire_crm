from __future__ import annotations

from sqlalchemy import text

from backend.db import SessionLocal

db = SessionLocal()
try:
    rows = db.execute(
        text(
            """
            SELECT p.status, count(1) AS n,
                   sum(CASE WHEN p.accountant_id IS NOT NULL THEN 1 ELSE 0 END) AS with_acc
            FROM pr_payments p
            JOIN purchase_requisitions pr ON pr.id = p.requisition_id
            WHERE pr.status IN ('approved', 'closed')
            GROUP BY p.status
            ORDER BY 1
            """
        )
    ).fetchall()
    print("by_status", rows)

    sent = db.execute(
        text(
            """
            SELECT pr.number, p.status, p.created_at::date AS created,
                   (p.accountant_id IS NOT NULL) AS has_acc,
                   coalesce(p.receipt_path, '') <> '' AS has_receipt_path,
                   (SELECT count(1) FROM pr_payment_attachments a WHERE a.payment_id = p.id) AS atts
            FROM pr_payments p
            JOIN purchase_requisitions pr ON pr.id = p.requisition_id
            WHERE pr.status IN ('approved', 'closed') AND p.status = 'sent'
            ORDER BY p.created_at
            LIMIT 50
            """
        )
    ).fetchall()
    print("sent_count", len(sent))
    for r in sent:
        print(" ", r)

    phases = db.execute(
        text(
            """
            SELECT pr.number, pr.status, pr.created_at::date,
                   (SELECT count(1) FROM pr_payments p WHERE p.requisition_id = pr.id AND p.status = 'sent') AS sent_pays,
                   (SELECT count(1) FROM pr_payments p WHERE p.requisition_id = pr.id AND p.status = 'paid') AS paid_pays
            FROM purchase_requisitions pr
            WHERE pr.status = 'approved'
            ORDER BY pr.created_at
            """
        )
    ).fetchall()
    print("approved_prs", len(phases))
    for r in phases:
        print(" ", r)

    om = db.execute(
        text(
            """
            SELECT jp.code, jp.title, u.login, u.display_name, u.is_active
            FROM job_positions jp
            LEFT JOIN users u ON u.id = jp.default_user_id
            WHERE jp.code = 'office_manager'
            """
        )
    ).fetchall()
    print("office_manager", om)

    notif = db.execute(
        text(
            """
            SELECT n.title, u.login, u.job_title, n.created_at::date, n.entity_id
            FROM notifications n
            JOIN users u ON u.id = n.user_id
            WHERE n.ntype = 'pr_payment'
            ORDER BY n.created_at DESC
            LIMIT 20
            """
        )
    ).fetchall()
    print("recent_payment_notifs:")
    for r in notif:
        print(" ", r)
finally:
    db.close()
