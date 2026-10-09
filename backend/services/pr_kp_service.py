"""ТС (техспецификация) по позициям PR: закупщик отправляет файл или отмечает «без ТС»; инициатор согласует."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import (
    PrKpOffer,
    PrKpOfferAttachment,
    PrKpOfferLine,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    User,
)
from backend.services import pr_payment_service as pays
from backend.services import pr_service as prs
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

KP_DIR = ROOT_DIR / "data" / "pr_kp"
KP_MAX_BYTES = 25 * 1024 * 1024
KP_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".docx", ".xlsx"}
KP_MAX_FILES = 10
KP_READY = {"approved", "skipped"}
KP_SENDABLE = {"none", "rejected"}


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
        raise HTTPException(status_code=404, detail="PR не найдена")
    return row


def _is_buyer(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> bool:
    return pays._can_manage(db, user, _get_pr(db, pr_id))


def _can_cancel_offer(db: Session, user: dict[str, Any], offer: PrKpOffer) -> bool:
    if offer.status not in {"sent", "approved", "pending", "cancelled"}:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    if str(offer.created_by_id) == user["id"]:
        return True
    return _is_buyer(db, user, offer.requisition_id)


def _is_creator(user: dict[str, Any], row: PurchaseRequisition) -> bool:
    return str(row.creator_id) == user["id"]


def _offer_dict(db: Session, offer: PrKpOffer, user: dict[str, Any]) -> dict[str, Any]:
    lines = []
    for ol in offer.lines or []:
        line = ol.line
        if not line:
            continue
        lines.append(
            {
                "id": str(line.id),
                "item_name": line.item_name,
                "specification": line.specification or "",
                "quantity": line.quantity,
                "unit": line.unit,
                "kp_status": line.kp_status or "none",
                "delivery_days_after_payment": ol.delivery_days_after_payment
                if ol.delivery_days_after_payment is not None
                else line.delivery_days_after_payment,
            }
        )
    atts = [
        {
            "id": str(a.id),
            "name": a.name,
            "size": int(a.size or 0),
            "url": f"/api/pr/{offer.requisition_id}/kp-offers/{offer.id}/attachments/{a.id}",
        }
        for a in (offer.attachments or [])
    ]
    can_decide = (
        offer.status == "sent"
        and offer.requisition
        and _is_creator(user, offer.requisition)
    )
    can_cancel = _can_cancel_offer(db, user, offer)
    if can_cancel and offer.status == "approved":
        pay_map = pays._line_payment_status_map(pays._load_payments(db, offer.requisition_id))
        for ol in offer.lines or []:
            st = (pay_map.get(ol.line_id) or {}).get("status") or "open"
            if st != "open":
                can_cancel = False
                break
    return {
        "id": str(offer.id),
        "pr_id": str(offer.requisition_id),
        "partner_id": str(offer.partner_id) if offer.partner_id else None,
        "partner_name": offer.partner.name if getattr(offer, "partner", None) else "",
        "status": offer.status,
        "kp_url": offer.kp_url or "",
        "comment": offer.comment or "",
        "decision_comment": offer.decision_comment or "",
        "created_at": offer.created_at.isoformat() if offer.created_at else None,
        "decided_at": offer.decided_at.isoformat() if offer.decided_at else None,
        "created_by": _user_brief(offer.created_by),
        "decided_by": _user_brief(offer.decided_by),
        "lines": lines,
        "attachments": atts,
        "can_decide": can_decide,
        "can_cancel": can_cancel,
    }


def list_kp_offers(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not prs._can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    offers = db.scalars(
        select(PrKpOffer)
        .where(PrKpOffer.requisition_id == pr_id, PrKpOffer.status != "cancelled")
        .options(
            joinedload(PrKpOffer.created_by),
            joinedload(PrKpOffer.decided_by),
            joinedload(PrKpOffer.requisition),
            joinedload(PrKpOffer.partner),
            selectinload(PrKpOffer.attachments),
            selectinload(PrKpOffer.lines).joinedload(PrKpOfferLine.line),
        )
        .order_by(PrKpOffer.created_at.desc())
    ).unique().all()
    pay_map = pays._line_payment_status_map(pays._load_payments(db, pr_id))
    buyer = _is_buyer(db, user, pr_id)
    lines_out = []
    for line in sorted(row.lines, key=lambda x: x.sort_order):
        st = line.kp_status or "none"
        pay_st = (pay_map.get(line.id) or {}).get("status") or "open"
        lines_out.append(
            {
                "id": str(line.id),
                "item_name": line.item_name,
                "specification": line.specification or "",
                "quantity": line.quantity,
                "unit": line.unit,
                "kp_status": st,
                "delivery_days_after_payment": line.delivery_days_after_payment,
                "can_send_kp": buyer and st in KP_SENDABLE,
                "can_skip_kp": buyer and st in KP_SENDABLE,
                "can_unskip_kp": buyer and st == "skipped" and pay_st == "open",
            }
        )
    return {
        "pr_id": str(row.id),
        "pr_status": row.status,
        "request_no": row.request_no or row.number or "",
        "cost_code": row.cost_code or "",
        "can_send": buyer and row.status in {"approved", "in_approval"},
        "can_set_request_no": False,
        "can_decide": _is_creator(user, row),
        "lines": lines_out,
        "offers": [_offer_dict(db, o, user) for o in offers],
    }


def create_kp_offer(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    *,
    line_ids: list[uuid.UUID],
    partner_id: uuid.UUID | None,
    delivery_days_by_line: dict[uuid.UUID, int] | None = None,
    kp_url: str | None,
    comment: str,
    files: list[UploadFile],
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _is_buyer(db, user, pr_id):
        raise HTTPException(status_code=403, detail="Только назначенный закупщик может отправлять ТС")
    if row.status not in {"approved", "in_approval"}:
        raise HTTPException(status_code=400, detail="ТС можно отправлять после согласования у гендира")
    url = (kp_url or "").strip()[:1024] or None
    comment_text = (comment or "").strip()[:2000] or None
    files = [f for f in (files or []) if f is not None and getattr(f, "filename", None)]
    if not url and not files and not comment_text:
        raise HTTPException(
            status_code=400,
            detail="Укажите ссылку, прикрепите файл или напишите комментарий (хотя бы одно)",
        )
    if len(files) > KP_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {KP_MAX_FILES} файлов")
    days_map = delivery_days_by_line or {}
    by_id = {l.id: l for l in row.lines}
    chosen: list[PurchaseRequisitionLine] = []
    for lid in line_ids:
        line = by_id.get(lid)
        if not line:
            continue
        st = line.kp_status or "none"
        if st == "pending":
            raise HTTPException(
                status_code=400, detail=f'Позиция «{line.item_name}» уже ждёт решения по ТС — сначала отмените отправку'
            )
        if st == "approved":
            raise HTTPException(
                status_code=400, detail=f'Позиция «{line.item_name}» уже согласована по ТС'
            )
        if st == "skipped":
            raise HTTPException(
                status_code=400,
                detail=f'Позиция «{line.item_name}» отмечена «Без ТС». Снимите отметку, чтобы отправить ТС',
            )
        days = days_map.get(lid)
        if days is None:
            raise HTTPException(
                status_code=400,
                detail=f'Укажите срок доставки после оплаты (раб. дни) для «{line.item_name}»',
            )
        try:
            days_i = int(days)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f'Некорректный срок доставки для «{line.item_name}»',
            ) from exc
        if days_i < 1 or days_i > 365:
            raise HTTPException(
                status_code=400,
                detail=f'Срок доставки для «{line.item_name}»: от 1 до 365 рабочих дней',
            )
        chosen.append(line)
    if not chosen:
        raise HTTPException(status_code=400, detail="Выберите хотя бы одну позицию для ТС")
    if partner_id is not None:
        from backend.models.orm import Partner

        if not db.get(Partner, partner_id):
            raise HTTPException(status_code=404, detail="Партнер не найден")

    offer = PrKpOffer(
        requisition_id=row.id,
        partner_id=partner_id,
        created_by_id=uuid.UUID(user["id"]),
        kp_url=url,
        comment=comment_text,
        status="sent",
    )
    db.add(offer)
    db.flush()
    for line in chosen:
        days_i = int(days_map[line.id])
        line.delivery_days_after_payment = days_i
        db.add(
            PrKpOfferLine(
                offer_id=offer.id,
                line_id=line.id,
                delivery_days_after_payment=days_i,
            )
        )
        line.kp_status = "pending"
    dest = KP_DIR / str(row.id) / str(offer.id)
    for file in files:
        path, original_name, _mime, size = save_validated_upload(file, dest, max_bytes=KP_MAX_BYTES)
        if path.suffix.lower() not in KP_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail="Допустимы PDF, Office или изображение")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        db.add(
            PrKpOfferAttachment(
                offer_id=offer.id,
                path=rel,
                name=(original_name or path.name)[:256],
                size=int(size or 0),
            )
        )
    notify(
        db,
        user_id=row.creator_id,
        ntype="pr_kp",
        title=f"P-{row.number}: ТС на согласование",
        body=f"Закупщик отправил ТС по {len(chosen)} поз. Согласуйте в карточке PR.",
        entity_type="pr",
        entity_id=str(row.id),
    )
    db.commit()
    return list_kp_offers(db, user, pr_id)


def decide_kp_offer(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
) -> dict[str, Any]:
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="decision: approved или rejected")
    row = _get_pr(db, pr_id)
    if not _is_creator(user, row):
        raise HTTPException(status_code=403, detail="ТС согласует только инициатор PR")
    offer = db.scalar(
        select(PrKpOffer)
        .where(PrKpOffer.id == offer_id, PrKpOffer.requisition_id == pr_id)
        .options(
            selectinload(PrKpOffer.lines).joinedload(PrKpOfferLine.line),
            joinedload(PrKpOffer.created_by),
        )
    )
    if not offer:
        raise HTTPException(status_code=404, detail="ТС не найдена")
    if offer.status != "sent":
        raise HTTPException(status_code=400, detail="Эта ТС уже рассмотрена")
    if decision == "rejected" and not (comment or "").strip():
        raise HTTPException(status_code=400, detail="Укажите причину отклонения ТС")
    offer.status = decision
    offer.decided_by_id = uuid.UUID(user["id"])
    offer.decided_at = _now()
    offer.decision_comment = (comment or "").strip()[:2000] or None
    new_status = "approved" if decision == "approved" else "rejected"
    for ol in offer.lines or []:
        if ol.line:
            ol.line.kp_status = new_status
    buyer_id = offer.created_by_id
    notify(
        db,
        user_id=buyer_id,
        ntype="pr_kp",
        title=f"P-{row.number}: ТС {'согласована' if decision == 'approved' else 'отклонена'}",
        body=offer.decision_comment
        or ("Можно переходить к оплате по этим позициям." if decision == "approved" else "Отправьте ТС повторно."),
        entity_type="pr",
        entity_id=str(row.id),
    )
    db.commit()
    return list_kp_offers(db, user, pr_id)


def cancel_kp_offer(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    offer = db.scalar(
        select(PrKpOffer)
        .where(PrKpOffer.id == offer_id, PrKpOffer.requisition_id == pr_id)
        .options(
            selectinload(PrKpOffer.lines).joinedload(PrKpOfferLine.line),
            selectinload(PrKpOffer.attachments),
        )
    )
    if not offer:
        raise HTTPException(status_code=404, detail="ТС не найдена")
    if not _can_cancel_offer(db, user, offer):
        raise HTTPException(status_code=403, detail="Отменить ТС может закупщик, автор отправки или админ")
    if offer.status not in {"sent", "approved", "cancelled"}:
        raise HTTPException(status_code=400, detail="Эту ТС уже нельзя отменить")
    pay_map = pays._line_payment_status_map(pays._load_payments(db, pr_id))
    busy = []
    for ol in offer.lines or []:
        pay_st = (pay_map.get(ol.line_id) or {}).get("status") or "open"
        if pay_st != "open":
            busy.append(ol.line.item_name if ol.line else "позиция")
    if busy:
        raise HTTPException(
            status_code=400,
            detail="Нельзя отменить: по позициям уже идёт оплата — " + ", ".join(busy[:5]),
        )
    names = []
    for ol in offer.lines or []:
        if not ol.line:
            continue
        if (ol.line.kp_status or "none") in {"pending", "approved"}:
            ol.line.kp_status = "none"
        ol.line.delivery_days_after_payment = None
        names.append(ol.line.item_name)
    for att in list(offer.attachments or []):
        if att.path:
            remove_file(ROOT_DIR / att.path)
    dest = KP_DIR / str(offer.requisition_id) / str(offer.id)
    if dest.is_dir():
        import shutil
        shutil.rmtree(dest, ignore_errors=True)
    db.delete(offer)
    notify(
        db,
        user_id=row.creator_id,
        ntype="pr_kp",
        title=f"P-{row.number}: ТС отменена",
        body="Ошибочная ТС удалена"
        + (f" ({', '.join(names[:5])})." if names else ".")
        + " Можно отправить заново или отметить «Без ТС».",
        entity_type="pr",
        entity_id=str(row.id),
    )
    db.commit()
    return list_kp_offers(db, user, pr_id)


def set_kp_skip(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    *,
    line_id: uuid.UUID,
    skip: bool,
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _is_buyer(db, user, pr_id):
        raise HTTPException(status_code=403, detail="Отметку «Без ТС» ставит закупщик")
    if row.status not in {"approved", "in_approval"}:
        raise HTTPException(status_code=400, detail="Сначала дождитесь согласования PR")
    line = next((l for l in row.lines if l.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Позиция не найдена")
    st = line.kp_status or "none"
    if skip:
        if st == "skipped":
            return list_kp_offers(db, user, pr_id)
        if st == "pending":
            raise HTTPException(
                status_code=400,
                detail="Сначала отмените отправленную ТС по этой позиции",
            )
        if st == "approved":
            raise HTTPException(status_code=400, detail="ТС по позиции уже согласована")
        if st not in KP_SENDABLE:
            raise HTTPException(status_code=400, detail="Нельзя отметить «Без ТС» в текущем статусе")
        line.kp_status = "skipped"
    else:
        if st != "skipped":
            raise HTTPException(status_code=400, detail="Позиция не отмечена «Без ТС»")
        pay_map = pays._line_payment_status_map(pays._load_payments(db, pr_id))
        pay_st = (pay_map.get(line.id) or {}).get("status") or "open"
        if pay_st != "open":
            raise HTTPException(status_code=400, detail="Нельзя снять отметку: позиция уже в оплате")
        line.kp_status = "none"
    db.commit()
    return list_kp_offers(db, user, pr_id)


def get_kp_attachment(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> tuple[Path, str]:
    row = _get_pr(db, pr_id)
    if not prs._can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    att = db.get(PrKpOfferAttachment, attachment_id)
    if not att or att.offer_id != offer_id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    offer = db.get(PrKpOffer, offer_id)
    if not offer or offer.requisition_id != pr_id:
        raise HTTPException(status_code=404, detail="ТС не найдена")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.name
