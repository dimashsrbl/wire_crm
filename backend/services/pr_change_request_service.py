"""Запросы на правку PR: пользователь предлагает замену, админ одобряет или отклоняет."""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import (
    PrChangeRequest,
    PrKpOffer,
    PrKpOfferAttachment,
    PrPayment,
    PrPaymentAttachment,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    User,
)
from backend.services import pr_service as prs
from backend.services.notification_service import notify
from backend.upload_security import save_validated_upload
from backend.user_names import user_name_fields

CHANGE_DIR = ROOT_DIR / "data" / "pr_change_requests"
FILE_MAX_BYTES = 25 * 1024 * 1024
FILE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".docx", ".xlsx"}
FILE_TYPES = {"payment_file", "kp_file"}
TEXT_TYPES = {"cost_code", "request_reason", "line_name", "line_spec", "line_qty", "line_unit", "line_price", "other"}
CHANGE_TYPES = FILE_TYPES | TEXT_TYPES

TYPE_LABELS = {
    "payment_file": "Файл оплаты / договора",
    "kp_file": "Файл ТС",
    "cost_code": "Cost Code",
    "request_reason": "Обоснование",
    "line_name": "Наименование позиции",
    "line_spec": "Характеристика позиции",
    "line_qty": "Количество",
    "line_unit": "Ед. изм.",
    "line_price": "Цена до, ₸",
    "other": "Другое",
}

PAYMENT_KIND_LABELS = {
    "payment": "Платёжка",
    "contract": "Договор",
    "receipt": "Скан оплаты",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "login": user.login,
    }


def _get_pr(db: Session, pr_id: uuid.UUID) -> PurchaseRequisition:
    row = db.get(PurchaseRequisition, pr_id)
    if not row:
        raise HTTPException(status_code=404, detail="PR не найден")
    return row


def _require_view(db: Session, user: dict[str, Any], row: PurchaseRequisition) -> None:
    if not prs._can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа к этому PR")


def _admin_users(db: Session) -> list[User]:
    return list(
        db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))).all()
    )


def _dict(row: PrChangeRequest) -> dict[str, Any]:
    pr = row.requisition
    return {
        "id": str(row.id),
        "requisition_id": str(row.requisition_id),
        "pr_number": f"P-{pr.number}" if pr else None,
        "change_type": row.change_type,
        "change_type_label": TYPE_LABELS.get(row.change_type, row.change_type),
        "target_id": str(row.target_id) if row.target_id else None,
        "from_value": row.from_value or "",
        "to_value": row.to_value or "",
        "comment": row.comment or "",
        "has_file": bool(row.new_file_path),
        "new_file_name": row.new_file_name or "",
        "file_url": f"/api/pr/change-requests/{row.id}/file" if row.new_file_path else None,
        "status": row.status,
        "requester": _user_brief(row.requester),
        "decided_by": _user_brief(row.decided_by),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decision_comment": row.decision_comment or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _load(db: Session, cr_id: uuid.UUID) -> PrChangeRequest:
    row = db.scalar(
        select(PrChangeRequest)
        .where(PrChangeRequest.id == cr_id)
        .options(
            joinedload(PrChangeRequest.requester),
            joinedload(PrChangeRequest.decided_by),
            joinedload(PrChangeRequest.requisition),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запрос не найден")
    return row


def list_options(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    _require_view(db, user, row)
    header = [
        {
            "id": "cost_code",
            "change_type": "cost_code",
            "label": f"Cost Code ({row.cost_code or 'не указан'})",
            "from_value": row.cost_code or "",
            "input": "cost_code",
        },
        {
            "id": "request_reason",
            "change_type": "request_reason",
            "label": "Обоснование / причина заявки",
            "from_value": row.request_reason or "",
            "input": "textarea",
        },
    ]
    lines: list[dict[str, Any]] = []
    for i, line in enumerate(sorted(row.lines, key=lambda x: x.sort_order), start=1):
        prefix = f"Поз. {i}: {(line.item_name or '')[:60]}"
        lid = str(line.id)
        lines.extend(
            [
                {
                    "id": f"line_name:{lid}",
                    "change_type": "line_name",
                    "target_id": lid,
                    "label": f"{prefix} — наименование",
                    "from_value": line.item_name or "",
                    "input": "text",
                },
                {
                    "id": f"line_spec:{lid}",
                    "change_type": "line_spec",
                    "target_id": lid,
                    "label": f"{prefix} — характеристика",
                    "from_value": line.specification or "",
                    "input": "textarea",
                },
                {
                    "id": f"line_qty:{lid}",
                    "change_type": "line_qty",
                    "target_id": lid,
                    "label": f"{prefix} — количество",
                    "from_value": line.quantity or "",
                    "input": "text",
                },
                {
                    "id": f"line_unit:{lid}",
                    "change_type": "line_unit",
                    "target_id": lid,
                    "label": f"{prefix} — ед. изм.",
                    "from_value": line.unit or "",
                    "input": "text",
                },
                {
                    "id": f"line_price:{lid}",
                    "change_type": "line_price",
                    "target_id": lid,
                    "label": f"{prefix} — цена до, ₸",
                    "from_value": line.price_to or "",
                    "input": "price",
                },
            ]
        )
    files: list[dict[str, Any]] = []
    payments = db.scalars(
        select(PrPayment)
        .where(PrPayment.requisition_id == pr_id)
        .options(selectinload(PrPayment.attachments))
        .order_by(PrPayment.created_at)
    ).all()
    for p in payments:
        for att in p.attachments or []:
            kind_label = PAYMENT_KIND_LABELS.get(att.kind, att.kind)
            files.append(
                {
                    "id": f"payment_file:{att.id}",
                    "change_type": "payment_file",
                    "target_id": str(att.id),
                    "label": f"{kind_label}: {att.name}",
                    "from_value": att.name,
                    "input": "file",
                }
            )
    offers = db.scalars(
        select(PrKpOffer)
        .where(PrKpOffer.requisition_id == pr_id)
        .options(selectinload(PrKpOffer.attachments))
        .order_by(PrKpOffer.created_at)
    ).all()
    for offer in offers:
        for att in offer.attachments or []:
            files.append(
                {
                    "id": f"kp_file:{att.id}",
                    "change_type": "kp_file",
                    "target_id": str(att.id),
                    "label": f"ТС: {att.name}",
                    "from_value": att.name,
                    "input": "file",
                }
            )
    other = [
        {
            "id": "other",
            "change_type": "other",
            "label": "Другое (опишите в комментарии)",
            "from_value": "",
            "input": "text",
        }
    ]
    groups = [
        {"key": "header", "label": "Реквизиты PR", "items": header},
        {"key": "lines", "label": "Позиции", "items": lines},
        {"key": "files", "label": "Файлы", "items": files},
        {"key": "other", "label": "Прочее", "items": other},
    ]
    return {"groups": groups}


def list_for_pr(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> list[dict[str, Any]]:
    row = _get_pr(db, pr_id)
    _require_view(db, user, row)
    rows = db.scalars(
        select(PrChangeRequest)
        .where(PrChangeRequest.requisition_id == pr_id)
        .options(
            joinedload(PrChangeRequest.requester),
            joinedload(PrChangeRequest.decided_by),
            joinedload(PrChangeRequest.requisition),
        )
        .order_by(PrChangeRequest.created_at.desc())
    ).all()
    return [_dict(r) for r in rows]


def list_admin(db: Session, user: dict[str, Any], status: str | None = "pending") -> list[dict[str, Any]]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    ensure_pending_change_notifications(db)
    q = select(PrChangeRequest).options(
        joinedload(PrChangeRequest.requester),
        joinedload(PrChangeRequest.decided_by),
        joinedload(PrChangeRequest.requisition),
    )
    if status and status != "all":
        q = q.where(PrChangeRequest.status == status)
    q = q.order_by(PrChangeRequest.created_at.desc())
    return [_dict(r) for r in db.scalars(q).all()]


def _notify_admins_pr_change(
    db: Session,
    user: dict[str, Any],
    *,
    pr_no: str,
    label: str,
    who: str,
    cr_id: uuid.UUID,
) -> None:
    admins = _admin_users(db)
    recipients = [a for a in admins if str(a.id) != user["id"]]
    if not recipients:
        recipients = admins
    for admin in recipients:
        is_self = str(admin.id) == user["id"]
        notify(
            db,
            user_id=admin.id,
            ntype="pr_change_request",
            title=f"{pr_no}: запрос правки",
            body=(
                f"Запрос на изменение «{label}» ожидает одобрения в разделе «Правки PR»."
                if is_self
                else f"{who} просит изменить «{label}»."
            ),
            entity_type="pr_change_request",
            entity_id=str(cr_id),
        )


def ensure_pending_change_notifications(db: Session) -> int:
    """Уведомления для pending-запросов, если их ещё не создавали (например, до фикса)."""
    from backend.models.orm import Notification

    pending = db.scalars(select(PrChangeRequest).where(PrChangeRequest.status == "pending")).all()
    created = 0
    for cr in pending:
        admins = _admin_users(db)
        if not admins:
            continue
        pr = cr.requisition or db.get(PurchaseRequisition, cr.requisition_id)
        pr_no = f"P-{pr.number}" if pr else "PR"
        label = TYPE_LABELS.get(cr.change_type, cr.change_type)
        for admin in admins:
            exists = db.scalar(
                select(Notification.id)
                .where(
                    Notification.user_id == admin.id,
                    Notification.type == "pr_change_request",
                    Notification.entity_id == str(cr.id),
                )
                .limit(1)
            )
            if exists:
                continue
            notify(
                db,
                user_id=admin.id,
                ntype="pr_change_request",
                title=f"{pr_no}: запрос правки",
                body=f"Запрос на изменение «{label}» ожидает одобрения.",
                entity_type="pr_change_request",
                entity_id=str(cr.id),
            )
            created += 1
    if created:
        db.commit()
    return created
    dest = CHANGE_DIR / str(cr_id)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=FILE_MAX_BYTES)
    if path.suffix.lower() not in FILE_SUFFIXES:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=415, detail="Допустимы PDF, Office или изображение")
    rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    return rel, (original_name or path.name)[:256]


def create(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    *,
    change_type: str,
    target_id: uuid.UUID | None,
    to_value: str,
    comment: str,
    file: UploadFile | None,
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    _require_view(db, user, row)
    change_type = (change_type or "").strip()
    if change_type not in CHANGE_TYPES:
        raise HTTPException(status_code=400, detail="Неизвестный тип изменения")
    from_value = ""
    if change_type == "cost_code":
        from_value = row.cost_code or ""
        if not (to_value or "").strip():
            raise HTTPException(status_code=400, detail="Укажите новый Cost Code")
    elif change_type == "request_reason":
        from_value = row.request_reason or ""
        if not (to_value or "").strip():
            raise HTTPException(status_code=400, detail="Укажите новый текст обоснования")
    elif change_type in {"line_name", "line_spec", "line_qty", "line_unit", "line_price"}:
        if not target_id:
            raise HTTPException(status_code=400, detail="Не выбрана позиция")
        line = db.get(PurchaseRequisitionLine, target_id)
        if not line or line.requisition_id != pr_id:
            raise HTTPException(status_code=404, detail="Позиция не найдена")
        field = {
            "line_name": line.item_name,
            "line_spec": line.specification,
            "line_qty": line.quantity,
            "line_unit": line.unit,
            "line_price": line.price_to,
        }[change_type]
        from_value = field or ""
        if not (to_value or "").strip():
            raise HTTPException(status_code=400, detail="Укажите новое значение")
        if change_type == "line_price":
            try:
                prs._parse_money(to_value)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Некорректная цена до") from exc
    elif change_type in FILE_TYPES:
        if not target_id:
            raise HTTPException(status_code=400, detail="Не выбран файл")
        if not file or not getattr(file, "filename", None):
            raise HTTPException(status_code=400, detail="Прикрепите новый файл")
        if change_type == "payment_file":
            att = db.get(PrPaymentAttachment, target_id)
            if not att:
                raise HTTPException(status_code=404, detail="Файл оплаты не найден")
            pay = db.get(PrPayment, att.payment_id)
            if not pay or pay.requisition_id != pr_id:
                raise HTTPException(status_code=404, detail="Файл оплаты не найден")
            from_value = att.name
        else:
            att = db.get(PrKpOfferAttachment, target_id)
            if not att:
                raise HTTPException(status_code=404, detail="Файл ТС не найден")
            offer = db.get(PrKpOffer, att.offer_id)
            if not offer or offer.requisition_id != pr_id:
                raise HTTPException(status_code=404, detail="Файл ТС не найден")
            from_value = att.name
        to_value = file.filename or "file"
    elif change_type == "other":
        if not (comment or "").strip() and not (to_value or "").strip():
            raise HTTPException(status_code=400, detail="Опишите, что нужно изменить")

    pending = db.scalar(
        select(PrChangeRequest).where(
            PrChangeRequest.requisition_id == pr_id,
            PrChangeRequest.change_type == change_type,
            PrChangeRequest.target_id == target_id,
            PrChangeRequest.status == "pending",
        )
    )
    if pending:
        raise HTTPException(status_code=400, detail="По этому пункту уже есть запрос на рассмотрении")

    cr = PrChangeRequest(
        requisition_id=pr_id,
        requester_id=uuid.UUID(user["id"]),
        change_type=change_type,
        target_id=target_id,
        from_value=(from_value or "")[:4000],
        to_value=(to_value or "").strip()[:4000] or None,
        comment=(comment or "").strip()[:4000] or None,
        status="pending",
    )
    db.add(cr)
    db.flush()
    if change_type in FILE_TYPES and file:
        rel, name = _save_new_file(cr.id, file)
        cr.new_file_path = rel
        cr.new_file_name = name
        cr.to_value = name

    pr_no = f"P-{row.number}"
    label = TYPE_LABELS.get(change_type, change_type)
    who = user.get("display_name") or user.get("login") or ""
    _notify_admins_pr_change(db, user, pr_no=pr_no, label=label, who=who, cr_id=cr.id)
    db.commit()
    return _dict(_load(db, cr.id))


def proposed_file_path(db: Session, user: dict[str, Any], cr_id: uuid.UUID) -> tuple[Path, str]:
    cr = _load(db, cr_id)
    row = cr.requisition or _get_pr(db, cr.requisition_id)
    is_admin = user.get("role") == "admin"
    is_requester = str(cr.requester_id) == user["id"]
    if not is_admin and not is_requester:
        _require_view(db, user, row)
    if not cr.new_file_path:
        raise HTTPException(status_code=404, detail="Файла нет")
    path = ROOT_DIR / cr.new_file_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, cr.new_file_name or path.name


def _copy_into(src_rel: str, dest_dir: Path) -> tuple[str, int]:
    src = ROOT_DIR / src_rel
    if not src.is_file():
        raise HTTPException(status_code=400, detail="Новый файл недоступен")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{uuid.uuid4().hex}{src.suffix.lower()}"
    shutil.copy2(src, dest)
    rel = str(dest.relative_to(ROOT_DIR)).replace("\\", "/")
    return rel, dest.stat().st_size


def _apply(db: Session, cr: PrChangeRequest) -> None:
    pr = cr.requisition or _get_pr(db, cr.requisition_id)
    t = cr.change_type
    if t == "cost_code":
        pr.cost_code = (cr.to_value or "").strip() or None
        return
    if t == "request_reason":
        pr.request_reason = (cr.to_value or "").strip() or None
        return
    if t in {"line_name", "line_spec", "line_qty", "line_unit", "line_price"}:
        if not cr.target_id:
            raise HTTPException(status_code=400, detail="Нет позиции")
        line = db.get(PurchaseRequisitionLine, cr.target_id)
        if not line or line.requisition_id != pr.id:
            raise HTTPException(status_code=404, detail="Позиция не найдена")
        val = (cr.to_value or "").strip()
        if t == "line_name":
            line.item_name = val[:512]
        elif t == "line_spec":
            line.specification = val
        elif t == "line_qty":
            line.quantity = val[:64]
        elif t == "line_price":
            try:
                prs._parse_money(val)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Некорректная цена до") from exc
            line.price_to = val[:64]
        else:
            line.unit = val[:64]
        return
    if t == "payment_file":
        att = db.get(PrPaymentAttachment, cr.target_id) if cr.target_id else None
        if not att or not cr.new_file_path:
            raise HTTPException(status_code=400, detail="Нельзя заменить файл")
        pay = db.get(PrPayment, att.payment_id)
        if not pay:
            raise HTTPException(status_code=404, detail="Платёжка не найдена")
        from backend.services.pr_payment_service import PAYMENT_DIR

        rel, size = _copy_into(cr.new_file_path, PAYMENT_DIR / str(pay.id))
        att.path = rel
        att.name = (cr.new_file_name or att.name)[:256]
        att.size = size
        if att.kind == "payment":
            pay.payment_path = rel
            pay.payment_name = att.name
        elif att.kind == "contract":
            pay.contract_path = rel
            pay.contract_name = att.name
        elif att.kind == "receipt":
            pay.receipt_path = rel
            pay.receipt_name = att.name
        return
    if t == "kp_file":
        att = db.get(PrKpOfferAttachment, cr.target_id) if cr.target_id else None
        if not att or not cr.new_file_path:
            raise HTTPException(status_code=400, detail="Нельзя заменить файл")
        offer = db.get(PrKpOffer, att.offer_id)
        if not offer:
            raise HTTPException(status_code=404, detail="ТС не найдена")
        from backend.services.pr_kp_service import KP_DIR

        rel, size = _copy_into(cr.new_file_path, KP_DIR / str(offer.id))
        att.path = rel
        att.name = (cr.new_file_name or att.name)[:256]
        att.size = size
        return
    # other — только фиксируем решение


def decide(
    db: Session,
    user: dict[str, Any],
    cr_id: uuid.UUID,
    *,
    decision: str,
    comment: str,
) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    cr = _load(db, cr_id)
    if cr.status != "pending":
        raise HTTPException(status_code=400, detail="Запрос уже рассмотрен")
    decision = (decision or "").strip()
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Нужно одобрить или отклонить")
    if decision == "approved":
        _apply(db, cr)
        cr.status = "approved"
    else:
        cr.status = "rejected"
    cr.decided_by_id = uuid.UUID(user["id"])
    cr.decided_at = _now()
    cr.decision_comment = (comment or "").strip()[:4000] or None
    pr = cr.requisition
    pr_no = f"P-{pr.number}" if pr else "PR"
    label = TYPE_LABELS.get(cr.change_type, cr.change_type)
    ok = decision == "approved"
    notify(
        db,
        user_id=cr.requester_id,
        ntype="pr_change_approved" if ok else "pr_change_rejected",
        title=f"{pr_no}: правка {'одобрена' if ok else 'отклонена'}",
        body=f"«{label}» {'применена' if ok else 'не принята'}."
        + (f" {cr.decision_comment}" if cr.decision_comment else ""),
        entity_type="pr",
        entity_id=str(cr.requisition_id),
    )
    db.commit()
    return _dict(_load(db, cr.id))
