from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.services.entity_history_service import log_form_revision
from backend.timeutil import fmt_date_ru
from backend.models.orm import (
    ApprovalInstance,
    ApprovalRouteStep,
    ApprovalRouteTemplate,
    ApprovalTask,
    ApprovalTaskAttachment,
    JobPosition,
    PurchaseRequisition,
    User,
)
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import format_short_name, user_name_fields

STAMP_MAX_BYTES = 5 * 1024 * 1024
STAMP_DIR = ROOT_DIR / "data" / "approvals"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "short_name": names["short_name"],
        "job_title": user.job_title or "",
    }


def _doc_notify_meta(db: Session, document_type: str, document_id: uuid.UUID) -> tuple[str, str]:
    """Возвращает (человекочитаемый номер документа, ФИО инициатора) для уведомлений."""
    if document_type == "pr":
        pr = db.get(PurchaseRequisition, document_id)
        if pr:
            label = f"PR P-{pr.number}"
            initiator = ""
            if pr.creator:
                initiator = format_short_name(
                    first_name=pr.creator.first_name,
                    last_name=pr.creator.last_name,
                    display_name=pr.creator.display_name,
                )
            return label, initiator
    return document_type.upper(), ""


def _approval_notify(db: Session, task: ApprovalTask, instance: ApprovalInstance) -> None:
    label, initiator = _doc_notify_meta(db, instance.document_type, instance.document_id)
    body = task.title
    if initiator:
        body = f"{task.title} · инициатор: {initiator}"
    title = f"На согласование: {label}"
    if instance.document_type == "pr":
        pr = db.get(PurchaseRequisition, instance.document_id)
        if pr and bool(getattr(pr, "buyer_sets_prices", False)):
            if task.step_key == "procurement":
                title = f"Заполните цены: {label}"
                body = f"Укажите цену по каждой позиции и передайте PR офис-менеджеру · инициатор: {initiator or '—'}"
            elif task.step_key == "office_manager":
                title = f"Печать и скан: {label}"
                body = f"Цены заполнены закупщиком. Распечатайте PR и загрузите подписанный скан · инициатор: {initiator or '—'}"
    notify(
        db,
        user_id=task.assignee_id,
        ntype="approval_pending",
        title=title,
        body=body,
        entity_type=instance.document_type,
        entity_id=str(instance.document_id),
    )


def _require_admin(user: dict[str, Any]) -> None:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только администратор")


def list_positions(db: Session) -> list[dict[str, Any]]:
    _ensure_job_positions(db)
    db.commit()
    rows = db.scalars(
        select(JobPosition).options(joinedload(JobPosition.default_user)).order_by(JobPosition.sort_order)
    ).all()
    return [
        {
            "id": str(p.id),
            "code": p.code,
            "title": p.title,
            "default_user_id": str(p.default_user_id) if p.default_user_id else None,
            "default_user": _user_brief(p.default_user),
            "is_active": p.is_active,
            "sort_order": p.sort_order,
        }
        for p in rows
    ]


def update_position(db: Session, user: dict[str, Any], position_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    _require_admin(user)
    pos = db.get(JobPosition, position_id)
    if not pos:
        raise HTTPException(status_code=404, detail="Должность не найдена")
    if "title" in data and data["title"] is not None:
        title = str(data["title"]).strip()
        if not title:
            raise HTTPException(status_code=400, detail="Укажите название должности")
        pos.title = title[:256]
    if "default_user_id" in data:
        raw = data["default_user_id"]
        if raw in (None, ""):
            pos.default_user_id = None
        else:
            uid = uuid.UUID(str(raw))
            holder = db.get(User, uid)
            if not holder or not holder.is_active:
                raise HTTPException(status_code=400, detail="Пользователь не найден")
            pos.default_user_id = uid
    if "is_active" in data and data["is_active"] is not None:
        pos.is_active = bool(data["is_active"])
    if "sort_order" in data and data["sort_order"] is not None:
        pos.sort_order = int(data["sort_order"])
    db.commit()
    return next(p for p in list_positions(db) if p["id"] == str(position_id))


def _ensure_job_positions(db: Session) -> dict[str, uuid.UUID]:
    defaults = [
        ("process_engineer", "Инженер-технолог / Process Engineer", 10),
        ("project_manager", "Проектный менеджер / Project manager", 20),
        ("head_of_finance", "Финансовый директор / Financial Director", 30),
        ("technical_director", "Технический директор / Technical Director", 40),
        ("office_manager", "Офис-менеджер / Office Manager", 45),
        ("ceo", "Генеральный директор / CEO", 50),
        ("procurement", "Ответственный специалист по закупкам / Procurement", 60),
    ]
    by_code: dict[str, uuid.UUID] = {}
    for code, title, sort_order in defaults:
        pos = db.scalar(select(JobPosition).where(JobPosition.code == code))
        if not pos:
            pos = JobPosition(code=code, title=title, sort_order=sort_order, is_active=True)
            db.add(pos)
            db.flush()
        else:
            pos.title = title
            pos.sort_order = sort_order
            pos.is_active = True
        by_code[code] = pos.id
    # Офис-менеджер: подставить держателя, если ещё не задан.
    om = db.get(JobPosition, by_code["office_manager"])
    if om and not om.default_user_id:
        holder = _find_user_for_job_position(db, om)
        if holder:
            om.default_user_id = holder.id
            db.flush()
    ceo_pos = db.get(JobPosition, by_code["ceo"])
    if ceo_pos:
        _resolve_ceo_holder(db, ceo_pos)
    return by_code


def ensure_pr_approval_route(db: Session) -> ApprovalRouteTemplate:
    """Гарантирует наличие активного маршрута PR (на случай, если Alembic не прогнался)."""
    positions = _ensure_job_positions(db)
    tpl = db.scalar(select(ApprovalRouteTemplate).where(ApprovalRouteTemplate.document_type == "pr"))
    if not tpl:
        tpl = ApprovalRouteTemplate(document_type="pr", name="Purchase Requisition", is_active=True)
        db.add(tpl)
        db.flush()
    else:
        tpl.is_active = True
        tpl.name = tpl.name or "Purchase Requisition"

    # Новый PR: согласующие → техдир назначает закупщика → закупщик заполняет цены → ОМ печатает и грузит скан.
    desired = [
        (10, 10, "originator", "Инициатор", "creator", None, "B19", "F19", "G19", False, False),
        (20, 20, "direct_manager", "Непосредственный руководитель", "direct_manager", None, "B22", "F22", "G22", False, False),
        (30, 30, "process_engineer", "Инженер-технолог", "position", "process_engineer", "B25", "F25", "G25", False, False),
        (30, 30, "project_manager", "Проектный менеджер", "position", "project_manager", "B26", "F26", "G26", False, False),
        (40, 40, "technical_director", "Технический директор", "position", "technical_director", "B29", "F29", "G29", False, False),
        (50, 50, "procurement", "Заполнение цен (закупщик)", "manual", "procurement", "B33", "F33", "G33", False, False),
        (60, 60, "office_manager", "Печать и скан подписей (гендиректор)", "position", "office_manager", "B31", "F31", "G31", False, True),
    ]
    desired_keys = {row[2] for row in desired}
    existing = {s.step_key: s for s in (tpl.steps or [])}

    for sort_order, parallel_group, key, title, mode, pos_code, name_cell, date_cell, dec_cell, stamp, needs_file in desired:
        step = existing.get(key)
        pos_id = positions.get(pos_code) if pos_code else None
        if step:
            step.title = title
            step.sort_order = sort_order
            step.parallel_group = parallel_group
            step.assignee_mode = mode
            step.position_id = pos_id
            step.excel_name_cell = name_cell
            step.excel_date_cell = date_cell
            step.excel_decision_cell = dec_cell
            step.requires_stamp = stamp
            step.requires_attachment = needs_file
            step.is_active = True
        else:
            db.add(
                ApprovalRouteStep(
                    template_id=tpl.id,
                    step_key=key,
                    title=title,
                    sort_order=sort_order,
                    parallel_group=parallel_group,
                    assignee_mode=mode,
                    position_id=pos_id,
                    excel_name_cell=name_cell,
                    excel_date_cell=date_cell,
                    excel_decision_cell=dec_cell,
                    requires_stamp=stamp,
                    requires_attachment=needs_file,
                    is_active=True,
                )
            )

    # Старые шаги (finance/ceo и прочие) отключаем, если они не в актуальном маршруте
    for step in list(tpl.steps or []):
        if step.step_key not in desired_keys:
            step.is_active = False

    db.commit()
    return db.scalars(
        select(ApprovalRouteTemplate)
        .where(ApprovalRouteTemplate.id == tpl.id)
        .options(selectinload(ApprovalRouteTemplate.steps).joinedload(ApprovalRouteStep.position))
    ).one()


def _get_template(db: Session, document_type: str) -> ApprovalRouteTemplate:
    tpl = db.scalars(
        select(ApprovalRouteTemplate)
        .where(ApprovalRouteTemplate.document_type == document_type, ApprovalRouteTemplate.is_active.is_(True))
        .options(selectinload(ApprovalRouteTemplate.steps).joinedload(ApprovalRouteStep.position))
    ).first()
    if document_type == "pr" and (not tpl or not any(s.is_active for s in (tpl.steps or []))):
        tpl = ensure_pr_approval_route(db)
    if not tpl:
        raise HTTPException(status_code=404, detail=f"Маршрут для {document_type} не настроен")
    return tpl


def get_route(db: Session, document_type: str) -> dict[str, Any]:
    tpl = _get_template(db, document_type)
    steps = sorted(tpl.steps, key=lambda s: (s.sort_order, s.step_key))
    return {
        "id": str(tpl.id),
        "document_type": tpl.document_type,
        "name": tpl.name,
        "steps": [_step_dict(s) for s in steps if s.is_active],
    }


def _step_dict(step: ApprovalRouteStep) -> dict[str, Any]:
    return {
        "id": str(step.id),
        "step_key": step.step_key,
        "title": step.title,
        "sort_order": step.sort_order,
        "parallel_group": step.parallel_group,
        "assignee_mode": step.assignee_mode,
        "position_id": str(step.position_id) if step.position_id else None,
        "position": (
            {"id": str(step.position.id), "code": step.position.code, "title": step.position.title}
            if step.position
            else None
        ),
        "excel_name_cell": step.excel_name_cell,
        "excel_date_cell": step.excel_date_cell,
        "excel_decision_cell": step.excel_decision_cell,
        "requires_stamp": step.requires_stamp,
        "requires_attachment": bool(getattr(step, "requires_attachment", False)),
        "is_active": step.is_active,
    }


def update_route_steps(
    db: Session, user: dict[str, Any], document_type: str, steps_payload: list[dict[str, Any]]
) -> dict[str, Any]:
    _require_admin(user)
    tpl = _get_template(db, document_type)
    by_id = {str(s.id): s for s in tpl.steps}
    if len(steps_payload) != len([s for s in tpl.steps if s.is_active]):
        # allow updating all known steps by id
        pass
    seen: set[str] = set()
    for item in steps_payload:
        sid = str(item.get("id") or "")
        step = by_id.get(sid)
        if not step:
            raise HTTPException(status_code=400, detail=f"Шаг не найден: {sid}")
        if sid in seen:
            raise HTTPException(status_code=400, detail="Дубликат шага")
        seen.add(sid)
        if "title" in item and item["title"] is not None:
            step.title = str(item["title"]).strip()[:256] or step.title
        if "sort_order" in item and item["sort_order"] is not None:
            step.sort_order = int(item["sort_order"])
        if "parallel_group" in item and item["parallel_group"] is not None:
            step.parallel_group = int(item["parallel_group"])
        if "assignee_mode" in item and item["assignee_mode"] is not None:
            mode = str(item["assignee_mode"])
            if mode not in {"creator", "direct_manager", "position", "manual"}:
                raise HTTPException(status_code=400, detail="Некорректный assignee_mode")
            step.assignee_mode = mode
        if "position_id" in item:
            raw = item["position_id"]
            if raw in (None, ""):
                step.position_id = None
            else:
                pid = uuid.UUID(str(raw))
                if not db.get(JobPosition, pid):
                    raise HTTPException(status_code=400, detail="Должность шага не найдена")
                step.position_id = pid
        if "excel_name_cell" in item:
            step.excel_name_cell = (str(item["excel_name_cell"]).strip().upper() or None) if item["excel_name_cell"] else None
        if "excel_date_cell" in item:
            step.excel_date_cell = (str(item["excel_date_cell"]).strip().upper() or None) if item["excel_date_cell"] else None
        if "excel_decision_cell" in item:
            step.excel_decision_cell = (
                (str(item["excel_decision_cell"]).strip().upper() or None) if item["excel_decision_cell"] else None
            )
        if "requires_stamp" in item and item["requires_stamp"] is not None:
            step.requires_stamp = bool(item["requires_stamp"])
        if "requires_attachment" in item and item["requires_attachment"] is not None:
            step.requires_attachment = bool(item["requires_attachment"])
        if "is_active" in item and item["is_active"] is not None:
            step.is_active = bool(item["is_active"])
    db.commit()
    return get_route(db, document_type)


def _active_instance(db: Session, document_type: str, document_id: uuid.UUID) -> ApprovalInstance | None:
    return db.scalars(
        select(ApprovalInstance)
        .where(
            ApprovalInstance.document_type == document_type,
            ApprovalInstance.document_id == document_id,
            ApprovalInstance.status == "in_progress",
        )
        .options(
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.route_step),
            selectinload(ApprovalInstance.tasks).selectinload(ApprovalTask.attachments),
        )
        .order_by(ApprovalInstance.created_at.desc())
    ).first()


def latest_instance(db: Session, document_type: str, document_id: uuid.UUID) -> ApprovalInstance | None:
    return db.scalars(
        select(ApprovalInstance)
        .where(ApprovalInstance.document_type == document_type, ApprovalInstance.document_id == document_id)
        .options(
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.route_step),
            selectinload(ApprovalInstance.tasks).selectinload(ApprovalTask.attachments),
        )
        .order_by(ApprovalInstance.created_at.desc())
    ).first()


def _task_dict(task: ApprovalTask, user: dict[str, Any] | None = None) -> dict[str, Any]:
    can_decide = False
    can_assign = False
    paused_for_revision = bool(
        task.instance and any(t.status == "revision" for t in (task.instance.tasks or []))
    )
    if (
        user
        and task.status == "pending"
        and task.assignee_id
        and str(task.assignee_id) == user["id"]
        and not paused_for_revision
    ):
        can_decide = True
    if user and task.status == "needs_assignee" and not paused_for_revision:
        can_assign = user.get("role") in {"admin", "management"} or _user_approved_previous(task, user)
    can_admin_reset = _can_admin_reset_task(task, user)
    attachments = [
        {
            "id": str(a.id),
            "name": a.name,
            "url": f"/api/approvals/tasks/{task.id}/attachments/{a.id}",
        }
        for a in (task.attachments or [])
    ]
    # Совместимость со старым одиночным вложением.
    if task.attachment_path and not attachments:
        attachments = [
            {
                "id": "legacy",
                "name": task.attachment_name or "файл",
                "url": f"/api/approvals/tasks/{task.id}/attachment",
            }
        ]
    return {
        "id": str(task.id),
        "step_key": task.step_key,
        "title": task.title,
        "sort_order": task.sort_order,
        "parallel_group": task.parallel_group,
        "status": task.status,
        "decision": task.decision,
        "comment": task.comment or "",
        "assignee": _user_brief(task.assignee),
        "assignee_id": str(task.assignee_id) if task.assignee_id else None,
        "requires_stamp": bool(task.route_step.requires_stamp) if task.route_step else False,
        "requires_attachment": bool(task.route_step.requires_attachment) if task.route_step else False,
        "has_signature": bool(task.signature_path),
        "signature_url": f"/api/approvals/tasks/{task.id}/signature" if task.signature_path else None,
        "has_attachment": bool(attachments),
        "attachment_name": attachments[0]["name"] if attachments else None,
        "attachment_url": attachments[0]["url"] if attachments else None,
        "attachments": attachments,
        "excel_name_cell": task.excel_name_cell,
        "excel_date_cell": task.excel_date_cell,
        "excel_decision_cell": task.excel_decision_cell,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "decided_at": task.decided_at.isoformat() if task.decided_at else None,
        "duration_seconds": (
            int((task.decided_at - task.started_at).total_seconds())
            if task.decided_at and task.started_at
            else None
        ),
        "can_decide": can_decide,
        "can_assign": can_assign,
        "can_admin_reset": can_admin_reset,
    }


def _user_approved_previous(task: ApprovalTask, user: dict[str, Any]) -> bool:
    instance = task.instance
    if not instance:
        return False
    prev_groups = {t.parallel_group for t in instance.tasks if t.sort_order < task.sort_order}
    if not prev_groups:
        return str(instance.created_by_id) == user["id"]
    max_prev = max(prev_groups)
    return any(
        t.parallel_group == max_prev
        and t.status == "approved"
        and t.assignee_id
        and str(t.assignee_id) == user["id"]
        for t in instance.tasks
    )


def instance_dict(instance: ApprovalInstance | None, user: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not instance:
        return None
    tasks = sorted(instance.tasks, key=lambda t: (t.sort_order, t.step_key))
    return {
        "id": str(instance.id),
        "document_type": instance.document_type,
        "document_id": str(instance.document_id),
        "status": instance.status,
        "created_at": instance.created_at.isoformat() if instance.created_at else None,
        "completed_at": instance.completed_at.isoformat() if instance.completed_at else None,
        "tasks": [_task_dict(t, user) for t in tasks],
        "current_stage": current_stage_label(instance),
    }


def current_stage_label(instance: ApprovalInstance | None) -> str | None:
    if not instance:
        return None
    if instance.status == "approved":
        return "Завершено"
    if instance.status == "rejected":
        return "Отклонено"
    if any(t.status == "revision" for t in instance.tasks):
        return "На доработке у инициатора"
    active = [t for t in instance.tasks if t.status in {"pending", "needs_assignee"}]
    if not active:
        return None
    group = min(t.parallel_group for t in active)
    titles = []
    seen: set[str] = set()
    for t in sorted(active, key=lambda x: (x.sort_order, x.step_key)):
        if t.parallel_group != group:
            continue
        if t.title in seen:
            continue
        seen.add(t.title)
        titles.append(t.title)
    return " · ".join(titles) if titles else None


def user_can_view_document(db: Session, user: dict[str, Any], document_type: str, document_id: uuid.UUID) -> bool:
    """Доступ к документу согласования: admin/management или assignee любой задачи в любом instance."""
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(ApprovalInstance)
        .where(
            ApprovalInstance.document_type == document_type,
            ApprovalInstance.document_id == document_id,
        )
        .options(selectinload(ApprovalInstance.tasks))
    ).all()
    return any(any(t.assignee_id == uid for t in inst.tasks) for inst in rows)


def document_ids_for_user(db: Session, user: dict[str, Any], document_type: str) -> set[uuid.UUID] | None:
    """None means all documents (admin/management). Иначе — где пользователь assignee в цепочке."""
    if user.get("role") in {"admin", "management"}:
        return None
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(ApprovalInstance)
        .where(ApprovalInstance.document_type == document_type)
        .options(selectinload(ApprovalInstance.tasks))
    ).all()
    ids: set[uuid.UUID] = set()
    for inst in rows:
        if any(t.assignee_id == uid for t in inst.tasks):
            ids.add(inst.document_id)
    return ids


def _resolve_assignee(
    db: Session,
    step: ApprovalRouteStep,
    *,
    creator_id: uuid.UUID,
    direct_manager_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if step.assignee_mode == "creator":
        return creator_id
    if step.assignee_mode == "direct_manager":
        return direct_manager_id
    if step.assignee_mode == "position":
        if not step.position_id:
            # Попробуем найти должность по step_key / коду шага
            pos = db.scalar(select(JobPosition).where(JobPosition.code == step.step_key))
            if pos:
                step.position_id = pos.id
        else:
            pos = step.position or db.get(JobPosition, step.position_id)
        if not pos:
            return None
        if pos.default_user_id:
            holder = db.get(User, pos.default_user_id)
            if holder and holder.is_active:
                return holder.id
        # Fallback: пользователь с похожей должностью в профиле / staff_positions
        holder = _find_user_for_job_position(db, pos)
        if holder:
            # Запомним, чтобы следующий раз не искать
            pos.default_user_id = holder.id
            db.flush()
            return holder.id
        return None
    if step.assignee_mode == "manual":
        # Закупщик и др.: назначает предыдущий согласующий (например техдир).
        return None
    return None


def _is_ceo_user(user: User | None) -> bool:
    """Гендире — не техдир и не пустой job_title с «генеральн»/CEO."""
    if not user or not user.is_active:
        return False
    jt = (user.job_title or "").lower()
    if not jt:
        return False
    if "техническ" in jt or "technical" in jt:
        return False
    return any(h in jt for h in ("генеральн", "гендиректор", "ген. директор", " ceo", "ceo ")) or jt.strip() == "ceo"


def _resolve_ceo_holder(db: Session, pos: JobPosition | None) -> User | None:
    """Держатель должности CEO: default_user только если это реально гендир."""
    if not pos:
        return None
    holder = pos.default_user
    if holder and _is_ceo_user(holder):
        return holder
    found = _find_user_for_job_position(db, pos)
    if found:
        if pos.default_user_id != found.id:
            pos.default_user_id = found.id
            db.flush()
        return found
    return None


def _find_user_for_job_position(db: Session, pos: JobPosition) -> User | None:
    """Ищем активного пользователя по job_title / staff position, если держатель job_positions не задан."""
    from backend.models.orm import StaffPosition

    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    if pos.code == "ceo":
        for u in users:
            if _is_ceo_user(u):
                return u
        return None

    hints = {
        "process_engineer": ("технолог", "process engineer", "инженер-технолог", "директор технолог"),
        "project_manager": ("проектн", "project manager", "проджект"),
        "technical_director": ("техническ директор", "technical director", "техдир", "тех. директор"),
        "office_manager": ("офис-менеджер", "офис менеджер", "office manager", "офисменеджер"),
        "head_of_finance": ("финанс", "finance", "главбух"),
        "ceo": ("генеральн директор", "ceo", "гендиректор", "ген. директор"),
        "procurement": ("закуп", "procurement"),
    }.get(pos.code, ())
    title_l = (pos.title or "").lower()
    # 1) exact-ish match on users.job_title
    for u in users:
        jt = (u.job_title or "").lower()
        if not jt:
            continue
        if title_l and (title_l in jt or jt in title_l):
            return u
        if any(h in jt for h in hints):
            return u
    # 2) staff_positions linked via user.position_id
    staff_rows = db.scalars(select(StaffPosition).where(StaffPosition.is_active.is_(True))).all()
    for sp in staff_rows:
        st = (sp.title or "").lower()
        if not st:
            continue
        if title_l and (title_l in st or st in title_l or any(h in st for h in hints)):
            for u in users:
                if u.position_id == sp.id:
                    return u
    return None


def _activate_next(db: Session, instance: ApprovalInstance) -> None:
    tasks = sorted(instance.tasks, key=lambda t: (t.sort_order, t.step_key))
    if any(t.status == "rejected" for t in tasks):
        return
    # Пока ждём доработку инициатора — дальше по цепочке не идём.
    if any(t.status == "revision" for t in tasks):
        return
    if any(t.status in {"pending", "needs_assignee"} for t in tasks):
        return

    waiting = [t for t in tasks if t.status == "waiting"]
    if not waiting:
        instance.status = "approved"
        instance.completed_at = _now()
        return

    next_group = min(t.parallel_group for t in waiting)
    wave = [t for t in waiting if t.parallel_group == next_group]
    for task in wave:
        if task.assignee_id:
            task.status = "pending"
            if task.started_at is None:
                task.started_at = _now()
        else:
            task.status = "needs_assignee"
        if task.assignee_id and task.status == "pending":
            _approval_notify(db, task, instance)


# Технолога с черновика PR не ставим. Проектный менеджер в каждой заявке.
PR_REMOVABLE_STEP_KEYS = frozenset({"process_engineer"})
PR_MANDATORY_STEP_KEYS = frozenset(
    {
        "originator",
        "direct_manager",
        "project_manager",
        "office_manager",
        "technical_director",
        "procurement",
    }
)
PR_DEFAULT_REMOVED_APPROVERS = ("process_engineer",)
# Строки Excel до финдира (B28) и техдира (B29): слоты под волну PE/PM/кастом.
PR_MID_EXCEL_ROWS = (25, 26, 27)
PR_MID_EXCEL_TITLES = {
    "process_engineer": "Инженер-технолог / Process Engineer",
    "project_manager": "Проектный менеджер / Project manager",
}


def _pr_customization(db: Session, document_id: uuid.UUID) -> dict[str, Any]:
    pr = db.get(PurchaseRequisition, document_id)
    raw = getattr(pr, "approval_customization_json", None) if pr else None
    if not isinstance(raw, dict):
        raw = {}
    removed = list(PR_DEFAULT_REMOVED_APPROVERS)
    customs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("custom_approvers") or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("user_id") or "").strip()
        if not uid or uid in seen:
            continue
        seen.add(uid)
        profile_job = ""
        try:
            holder = db.get(User, uuid.UUID(uid))
            if holder:
                profile_job = (holder.job_title or "").strip()
        except (ValueError, TypeError):
            holder = None
        client_job = (str(item.get("job_title") or "").strip())
        customs.append(
            {
                "user_id": uid,
                "job_title": (profile_job or client_job)[:256],
                "display_name": (str(item.get("display_name") or "").strip())[:256],
            }
        )
        if len(customs) >= 10:
            break
    return {"removed_step_keys": removed, "custom_approvers": customs}


def _assign_pr_mid_excel_cells(tasks: list[ApprovalTask]) -> None:
    """Раздаёт B25–B27 волне parallel_group=30 (PE/PM + кастом) по порядку."""
    mid = sorted(
        [t for t in tasks if t.parallel_group == 30],
        key=lambda t: (t.sort_order, t.step_key),
    )
    for i, task in enumerate(mid):
        if i >= len(PR_MID_EXCEL_ROWS):
            task.excel_name_cell = None
            task.excel_date_cell = None
            task.excel_decision_cell = None
            continue
        row = PR_MID_EXCEL_ROWS[i]
        task.excel_name_cell = f"B{row}"
        task.excel_date_cell = f"F{row}"
        task.excel_decision_cell = f"G{row}"


def start_approval(
    db: Session,
    user: dict[str, Any],
    *,
    document_type: str,
    document_id: uuid.UUID,
    creator_id: uuid.UUID,
    direct_manager_id: uuid.UUID | None,
) -> ApprovalInstance:
    if _active_instance(db, document_type, document_id):
        raise HTTPException(status_code=400, detail="Согласование уже запущено")

    tpl = _get_template(db, document_type)
    active_steps = sorted([s for s in tpl.steps if s.is_active], key=lambda s: (s.sort_order, s.step_key))
    if not active_steps:
        raise HTTPException(status_code=400, detail="В маршруте нет активных шагов")

    customization = _pr_customization(db, document_id) if document_type == "pr" else {
        "removed_step_keys": [],
        "custom_approvers": [],
    }
    removed = set(customization["removed_step_keys"])

    missing: list[str] = []
    resolved: list[tuple[ApprovalRouteStep, uuid.UUID | None]] = []
    for step in active_steps:
        if step.step_key in removed:
            continue
        assignee_id = _resolve_assignee(db, step, creator_id=creator_id, direct_manager_id=direct_manager_id)
        # Непосредственный руководитель необязателен: если не указан — шаг пропускаем.
        if step.assignee_mode == "direct_manager" and not assignee_id:
            continue
        if step.assignee_mode in {"creator", "direct_manager", "position"} and not assignee_id:
            missing.append(step.title)
        resolved.append((step, assignee_id))
    if missing:
        raise HTTPException(
            status_code=400,
            detail=(
                "Назначьте сотрудников на должности в админке → Согласования (не «Должности» отделов): "
                + "; ".join(missing)
            ),
        )

    custom_resolved: list[tuple[dict[str, Any], uuid.UUID]] = []
    for ca in customization["custom_approvers"]:
        try:
            uid = uuid.UUID(str(ca["user_id"]))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный доп. согласующий") from exc
        u = db.get(User, uid)
        if not u or not u.is_active:
            raise HTTPException(status_code=400, detail="Доп. согласующий не найден или неактивен")
        custom_resolved.append((ca, uid))

    instance = ApprovalInstance(
        document_type=document_type,
        document_id=document_id,
        template_id=tpl.id,
        status="in_progress",
        created_by_id=uuid.UUID(user["id"]),
    )
    db.add(instance)
    db.flush()

    now = _now()
    created_tasks: list[ApprovalTask] = []
    for step, assignee_id in resolved:
        task = ApprovalTask(
            instance_id=instance.id,
            route_step_id=step.id,
            step_key=step.step_key,
            title=step.title,
            sort_order=step.sort_order,
            parallel_group=step.parallel_group,
            assignee_id=assignee_id,
            status="waiting",
            excel_name_cell=step.excel_name_cell,
            excel_date_cell=step.excel_date_cell,
            excel_decision_cell=step.excel_decision_cell,
        )
        # Только первый шаг инициатора закрывается автоматически при отправке.
        if step.step_key == "originator":
            task.status = "approved"
            task.decision = "approved"
            task.decided_at = now
            task.assignee_id = creator_id
            task.started_at = now
        db.add(task)
        created_tasks.append(task)

    # Проектный менеджер уже в маршруте. Того же человека вторым шагом не дублируем.
    fixed_ids = {uid for step, uid in resolved if step.step_key == "project_manager" and uid}
    custom_resolved = [(ca, uid) for ca, uid in custom_resolved if uid not in fixed_ids]

    # Доп. согласующие — параллельно с проектным менеджером (parallel_group 30).
    for idx, (ca, uid) in enumerate(custom_resolved):
        u = db.get(User, uid)
        # Должность в цепочке — из профиля; кастомный текст только если в профиле пусто.
        title = ((u.job_title if u else "") or ca.get("job_title") or "Согласующий").strip()[:256]
        task = ApprovalTask(
            instance_id=instance.id,
            route_step_id=None,
            step_key=f"custom_{idx + 1}",
            title=title,
            sort_order=35 + idx,
            parallel_group=30,
            assignee_id=uid,
            status="waiting",
            excel_name_cell=None,
            excel_date_cell=None,
            excel_decision_cell=None,
        )
        db.add(task)
        created_tasks.append(task)

    if document_type == "pr":
        _assign_pr_mid_excel_cells(created_tasks)

    db.flush()
    instance = db.scalars(
        select(ApprovalInstance)
        .where(ApprovalInstance.id == instance.id)
        .options(
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.route_step),
        )
    ).one()
    _activate_next(db, instance)
    db.flush()
    return db.scalars(
        select(ApprovalInstance)
        .where(ApprovalInstance.id == instance.id)
        .options(
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.route_step),
        )
    ).one()


def list_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    uid = uuid.UUID(user["id"])
    tasks = db.scalars(
        select(ApprovalTask)
        .where(ApprovalTask.assignee_id == uid, ApprovalTask.status == "pending")
        .options(
            joinedload(ApprovalTask.instance),
            joinedload(ApprovalTask.assignee),
            joinedload(ApprovalTask.route_step),
        )
        .order_by(ApprovalTask.created_at.desc())
    ).all()
    result = []
    for task in tasks:
        inst = task.instance
        item: dict[str, Any] = {
            "task": _task_dict(task, user),
            "document_type": inst.document_type,
            "document_id": str(inst.document_id),
            "instance_status": inst.status,
        }
        if inst.document_type == "pr":
            pr = db.get(PurchaseRequisition, inst.document_id)
            if pr:
                item["document_number"] = f"P-{pr.number}"
        result.append(item)
    # also needs_assignee visible for potential assignees (previous approvers)
    pending_assign = db.scalars(
        select(ApprovalTask)
        .where(ApprovalTask.status == "needs_assignee")
        .options(
            joinedload(ApprovalTask.instance).selectinload(ApprovalInstance.tasks),
            joinedload(ApprovalTask.assignee),
            joinedload(ApprovalTask.route_step),
        )
        .order_by(ApprovalTask.created_at.desc())
    ).all()
    for task in pending_assign:
        task.instance  # ensure loaded
        td = _task_dict(task, user)
        if not td["can_assign"]:
            continue
        if any(r["task"]["id"] == td["id"] for r in result):
            continue
        inst = task.instance
        item = {
            "task": td,
            "document_type": inst.document_type,
            "document_id": str(inst.document_id),
            "instance_status": inst.status,
            "needs_assign": True,
        }
        if inst.document_type == "pr":
            pr = db.get(PurchaseRequisition, inst.document_id)
            if pr:
                item["document_number"] = f"P-{pr.number}"
        result.append(item)
    return result


def _get_task(db: Session, task_id: uuid.UUID) -> ApprovalTask:
    task = db.scalars(
        select(ApprovalTask)
        .where(ApprovalTask.id == task_id)
        .options(
            joinedload(ApprovalTask.instance).selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
            joinedload(ApprovalTask.instance).selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.route_step),
            joinedload(ApprovalTask.instance).selectinload(ApprovalInstance.tasks).selectinload(ApprovalTask.attachments),
            joinedload(ApprovalTask.assignee),
            joinedload(ApprovalTask.route_step),
            selectinload(ApprovalTask.attachments),
        )
    ).unique().first()
    if not task:
        raise HTTPException(status_code=404, detail="Задача согласования не найдена")
    return task


def _task_has_attachment(db: Session, task: ApprovalTask) -> bool:
    """Скан/файл шага: legacy-поле или строки в approval_task_attachments."""
    if task.attachment_path:
        return True
    if task.attachments:
        return True
    # На случай, если коллекция не подгрузилась — смотрим в БД напрямую.
    row = db.scalar(
        select(ApprovalTaskAttachment.id).where(ApprovalTaskAttachment.task_id == task.id).limit(1)
    )
    return row is not None


def assign_task(
    db: Session, user: dict[str, Any], task_id: uuid.UUID, assignee_id: uuid.UUID
) -> dict[str, Any]:
    task = _get_task(db, task_id)
    if task.status not in {"needs_assignee", "pending"}:
        raise HTTPException(status_code=400, detail="Нельзя назначить исполнителя на этом шаге")
    can = _task_dict(task, user)["can_assign"] or user.get("role") in {"admin", "management"}
    if not can:
        raise HTTPException(status_code=403, detail="Нет права назначать исполнителя")
    holder = db.get(User, assignee_id)
    if not holder or not holder.is_active:
        raise HTTPException(status_code=400, detail="Пользователь не найден")
    if task.step_key == "procurement":
        from backend.services import pr_service as prs

        if not prs.is_buyer_assignee_candidate_id(db, assignee_id):
            raise HTTPException(status_code=400, detail="Можно назначить только из отделов Закуп или Логистика")
    task.assignee_id = assignee_id
    if task.status == "needs_assignee":
        task.status = "pending"
        if task.started_at is None:
            task.started_at = _now()
        _approval_notify(db, task, task.instance)
    db.commit()
    return _task_dict(_get_task(db, task_id), user)


def _save_pr_line_reviews(
    db: Session, document_id: uuid.UUID, line_reviews: list[dict[str, Any]] | None
) -> None:
    if not line_reviews:
        return
    from backend.models.orm import PurchaseRequisitionLine

    by_id = {
        str(l.id): l
        for l in db.scalars(
            select(PurchaseRequisitionLine).where(PurchaseRequisitionLine.requisition_id == document_id)
        ).all()
    }
    for review in line_reviews:
        line = by_id.get(str(review.get("line_id")))
        if not line:
            continue
        decision = (review.get("decision") or "").strip().lower() or None
        if decision not in {None, "ok", "reject"}:
            decision = None
        line.review_decision = decision
        line.review_comment = (review.get("comment") or "").strip()[:2000] or None


def resume_approval_after_revision(
    db: Session,
    user: dict[str, Any],
    *,
    document_type: str,
    document_id: uuid.UUID,
) -> list[ApprovalTask]:
    """После правок инициатора: шаги revision → pending.
    Уже согласованные не трогаем — цепочка продолжается с того же места."""
    instance = _active_instance(db, document_type, document_id)
    if not instance:
        instance = latest_instance(db, document_type, document_id)
        if not instance or not any(t.status == "revision" for t in instance.tasks):
            raise HTTPException(status_code=400, detail="Нет согласования, ожидающего доработку")
        instance.status = "in_progress"
        instance.completed_at = None

    revision_tasks = [t for t in instance.tasks if t.status == "revision"]
    if not revision_tasks:
        raise HTTPException(status_code=400, detail="Нет шага, ожидающего повторного согласования")

    # Старый полный сброс (остальные шаги были skipped): вернём их в очередь waiting.
    if not any(t.status in {"waiting", "pending", "needs_assignee"} for t in instance.tasks):
        for t in instance.tasks:
            if t.status == "skipped":
                t.status = "waiting"
                t.decision = None
                t.decided_at = None
                t.comment = None

    now = _now()
    for task in revision_tasks:
        task.status = "pending"
        task.decision = None
        task.decided_at = None
        if task.started_at is None:
            task.started_at = now

    instance.status = "in_progress"
    instance.completed_at = None
    return revision_tasks


def decide_task(
    db: Session,
    user: dict[str, Any],
    task_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
    next_assignee_id: uuid.UUID | None = None,
    urgency_days: int | None = None,
    line_reviews: list[dict[str, Any]] | None = None,
    line_prices: list[dict[str, Any]] | None = None,
    remove_line_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    if decision not in {"approved", "rejected", "revision"}:
        raise HTTPException(status_code=400, detail="decision: approved, rejected или revision")
    task = _get_task(db, task_id)
    if task.status != "pending" or not task.assignee_id or str(task.assignee_id) != user["id"]:
        raise HTTPException(status_code=403, detail="Нет активной задачи на согласование")
    if any(t.status == "revision" for t in (task.instance.tasks if task.instance else [])):
        raise HTTPException(
            status_code=400,
            detail="PR на доработке у инициатора — дождитесь повторной отправки",
        )
    instance = task.instance
    pr = db.get(PurchaseRequisition, instance.document_id) if instance.document_type == "pr" else None
    buyer_prices_flow = bool(pr and getattr(pr, "buyer_sets_prices", False))

    # Офис-менеджер: скан подписей или «не согласовано» (кто-то отказался подписать).
    # Возврат на доработку с этого шага не используется.
    if task.step_key == "office_manager" and decision == "revision":
        raise HTTPException(
            status_code=400,
            detail="Офис-менеджер не может вернуть на доработку — используйте «Не согласовано»",
        )
    if buyer_prices_flow and task.step_key == "technical_director" and decision == "revision":
        raise HTTPException(
            status_code=400,
            detail="Технический директор назначает закупщика либо отклоняет PR",
        )
    if buyer_prices_flow and task.step_key == "procurement" and decision != "approved":
        raise HTTPException(
            status_code=400,
            detail="Закупщик заполняет цены и передаёт PR офис-менеджеру",
        )
    if task.route_step and task.route_step.requires_stamp and decision == "approved" and not task.signature_path:
        raise HTTPException(status_code=400, detail="Прикрепите скан печати / подписи")
    if (
        task.route_step
        and task.route_step.requires_attachment
        and decision == "approved"
        and not _task_has_attachment(db, task)
    ):
        raise HTTPException(
            status_code=400,
            detail="Прикрепите скан подписей: выберите файл и нажмите «Загрузить файл» (или «Подтвердить скан» — файл загрузится сам)",
        )
    if decision == "rejected" and not (comment or "").strip():
        raise HTTPException(status_code=400, detail="Укажите причину отклонения в комментарии")
    if decision == "revision" and not (comment or "").strip():
        raise HTTPException(status_code=400, detail="Укажите, что нужно доработать, в комментарии")

    # Отзывы закупщика по позициям сохраняем при любом решении (для PR).
    if instance.document_type == "pr":
        _save_pr_line_reviews(db, instance.document_id, line_reviews)

    # Техдир может исключить конкретные позиции из PR при согласовании.
    if (
        decision == "approved"
        and task.step_key == "technical_director"
        and instance.document_type == "pr"
        and remove_line_ids
    ):
        pr = db.get(PurchaseRequisition, instance.document_id)
        if pr:
            remove_set = {lid for lid in remove_line_ids}
            remaining = [l for l in pr.lines if l.id not in remove_set]
            if not remaining:
                raise HTTPException(status_code=400, detail="Нельзя удалить все позиции — оставьте хотя бы одну")
            for line in list(pr.lines):
                if line.id in remove_set:
                    db.delete(line)
            db.flush()

    # Доработка: уже согласованные шаги сохраняются. Этот шаг ждёт правок инициатора,
    # после «Отправить на согласование» снова решает тот же согласующий — дальше по цепочке.
    if decision == "revision":
        if instance.document_type != "pr":
            raise HTTPException(status_code=400, detail="Доработка доступна только для PR")
        task.decision = "revision"
        task.status = "revision"
        task.comment = (comment or "").strip()[:2000] or None
        task.decided_at = _now()
        if task.started_at is None:
            task.started_at = task.created_at or task.decided_at
        # Инстанс остаётся активным (in_progress): не сбрасываем и не пропускаем остальные шаги.
        instance.status = "in_progress"
        instance.completed_at = None
        pr = db.get(PurchaseRequisition, instance.document_id)
        if pr:
            who = user.get("short_name") or user.get("display_name") or task.title
            log_form_revision(
                db,
                actor=user,
                entity_type="pr",
                entity_id=str(pr.id),
                role=task.step_key,
                role_label=task.title,
                comment=task.comment or "",
            )
            notify(
                db,
                user_id=pr.creator_id,
                ntype="approval_revision",
                title=f"PR P-{pr.number}: нужна доработка",
                body=f"{who}: {task.comment}",
                entity_type="pr",
                entity_id=str(pr.id),
            )
        db.commit()
        return {
            "instance": instance_dict(latest_instance(db, instance.document_type, instance.document_id), user),
            "document_status": "revision",
        }

    if buyer_prices_flow and decision == "approved" and task.step_key == "procurement":
        from backend.services import pr_service as prs

        prs.apply_procurement_prices(db, user, instance.document_id, line_prices)

    # Техдир назначает следующего исполнителя и задаёт срочность.
    # Шаг procurement ещё в waiting — assignee проставляем здесь.
    if decision == "approved" and task.step_key == "technical_director":
        if not next_assignee_id:
            raise HTTPException(status_code=400, detail="Выберите ответственного закупщика или логиста")
        holder = db.get(User, next_assignee_id)
        if not holder or not holder.is_active:
            raise HTTPException(status_code=400, detail="Сотрудник не найден")
        from backend.services import pr_service as prs

        if buyer_prices_flow:
            if not prs.is_procurement_user_id(db, next_assignee_id):
                raise HTTPException(status_code=400, detail="Назначьте сотрудника отдела Закуп")
        elif not prs.is_buyer_assignee_candidate_id(db, next_assignee_id):
            raise HTTPException(status_code=400, detail="Можно назначить только из отделов Закуп или Логистика")
        if urgency_days not in prs.URGENCY_DAYS_ALLOWED:
            raise HTTPException(status_code=400, detail="Укажите срочность PR (3, 7, 14 или 30 дней)")
        if instance.document_type == "pr":
            from datetime import timedelta

            pr = db.get(PurchaseRequisition, instance.document_id)
            if pr:
                pr.urgency_days = urgency_days
                pr.due_date = _now() + timedelta(days=urgency_days)
                pr.urgency_reminder_sent_at = None
        for other in instance.tasks:
            if other.step_key == "procurement" and other.status in {"waiting", "needs_assignee", "pending"}:
                other.assignee_id = next_assignee_id

    next_empty: list[ApprovalTask] = []
    if decision == "approved" and task.step_key != "technical_director":
        siblings_pending = [
            t
            for t in instance.tasks
            if t.parallel_group == task.parallel_group and t.id != task.id and t.status == "pending"
        ]
        if not siblings_pending:
            waiting = [t for t in instance.tasks if t.status == "waiting"]
            if waiting:
                next_group = min(t.parallel_group for t in waiting)
                next_empty = [t for t in waiting if t.parallel_group == next_group and not t.assignee_id]
                if next_empty and not next_assignee_id:
                    raise HTTPException(
                        status_code=400,
                        detail="Назначьте следующего исполнителя (например, специалиста по закупкам)",
                    )
                if next_assignee_id and next_empty:
                    holder = db.get(User, next_assignee_id)
                    if not holder or not holder.is_active:
                        raise HTTPException(status_code=400, detail="Исполнитель не найден")

    task.decision = decision
    task.status = decision
    task.comment = (comment or "").strip()[:2000] or None
    task.decided_at = _now()
    if task.started_at is None:
        task.started_at = task.created_at or task.decided_at

    if decision == "rejected":
        instance.status = "rejected"
        instance.completed_at = _now()
        for other in instance.tasks:
            if other.status in {"waiting", "pending", "needs_assignee"}:
                other.status = "skipped"
        if instance.document_type == "pr":
            pr = db.get(PurchaseRequisition, instance.document_id)
            if pr and pr.creator_id:
                who = user.get("short_name") or user.get("display_name") or task.title
                notify(
                    db,
                    user_id=pr.creator_id,
                    ntype="approval_rejected",
                    title=f"PR P-{pr.number}: отклонено",
                    body=f"{who}: {task.comment or 'Без комментария'}",
                    entity_type="pr",
                    entity_id=str(pr.id),
                )
        db.commit()
        return {
            "instance": instance_dict(latest_instance(db, instance.document_type, instance.document_id), user),
            "document_status": "rejected",
        }

    if next_assignee_id and next_empty:
        for other in next_empty:
            other.assignee_id = next_assignee_id

    _activate_next(db, instance)

    # Старый маршрут: после ОМ техдир назначал закупщика, а его шаг закрывался автоматически.
    # В новом маршруте закупщик сам заполняет цены и передаёт PR офис-менеджеру.
    # Старые PR: initiator_ceo_scan по-прежнему закрывает цепочку сам.
    if decision == "approved" and instance.document_type == "pr" and not buyer_prices_flow:
        peer_ok = False
        if task.step_key == "initiator_ceo_scan":
            peer_ok = True
        elif task.step_key == "technical_director":
            om_tasks = [t for t in instance.tasks if t.step_key == "office_manager"]
            peer_ok = bool(om_tasks) and all(t.status == "approved" for t in om_tasks)
        if peer_ok:
            for other in instance.tasks:
                if other.step_key == "procurement" and other.status in {"pending", "waiting", "needs_assignee"}:
                    other.status = "approved"
                    other.decision = "approved"
                    other.decided_at = _now()
                    if other.started_at is None:
                        other.started_at = other.created_at or other.decided_at
                if other.step_key == "initiator_kp" and other.status in {"waiting", "pending", "needs_assignee"}:
                    other.status = "skipped"
            _activate_next(db, instance)

    db.commit()
    inst = latest_instance(db, instance.document_type, instance.document_id)
    doc_status = "in_approval"
    if inst and inst.status == "approved":
        doc_status = "approved"
        if instance.document_type == "pr":
            pr = db.get(PurchaseRequisition, instance.document_id)
            if pr and pr.creator_id:
                notify(
                    db,
                    user_id=pr.creator_id,
                    ntype="approval_approved",
                    title=f"PR P-{pr.number}: согласовано",
                    body="Все шаги согласования пройдены. Можно переходить к закупке и оплате.",
                    entity_type="pr",
                    entity_id=str(pr.id),
                )
    elif inst and inst.status == "rejected":
        doc_status = "rejected"
    return {"instance": instance_dict(inst, user), "document_status": doc_status}


def upload_stamp(
    db: Session, user: dict[str, Any], task_id: uuid.UUID, file: UploadFile
) -> dict[str, Any]:
    task = _get_task(db, task_id)
    if task.status != "pending" or not task.assignee_id or str(task.assignee_id) != user["id"]:
        raise HTTPException(status_code=403, detail="Нельзя прикрепить подпись к этой задаче")
    dest = STAMP_DIR / str(task.id)
    path, _name, _mime, _size = save_validated_upload(file, dest, max_bytes=STAMP_MAX_BYTES)
    # allow only images
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Нужен файл изображения (PNG/JPEG/WebP/GIF)")
    if task.signature_path:
        remove_file(ROOT_DIR / task.signature_path)
    rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    task.signature_path = rel
    db.commit()
    return _task_dict(_get_task(db, task_id), user)


ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
ATTACHMENT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".docx", ".xlsx"}


def upload_attachment(
    db: Session, user: dict[str, Any], task_id: uuid.UUID, files: list[UploadFile]
) -> dict[str, Any]:
    """Прикрепление одного или нескольких файлов (например, несколько КП) — файлы добавляются."""
    task = _get_task(db, task_id)
    if task.status != "pending" or not task.assignee_id or str(task.assignee_id) != user["id"]:
        raise HTTPException(status_code=403, detail="Нельзя прикрепить файл к этой задаче")
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не переданы")
    dest = STAMP_DIR / str(task.id) / "files"
    last_rel = None
    last_name = None
    for file in files:
        path, original_name, _mime, size = save_validated_upload(file, dest, max_bytes=ATTACHMENT_MAX_BYTES)
        if path.suffix.lower() not in ATTACHMENT_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail="Допустимы PDF, Office или изображение")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        name = (original_name or path.name)[:256]
        db.add(
            ApprovalTaskAttachment(
                task_id=task.id,
                path=rel,
                name=name,
                size=int(size or 0),
            )
        )
        last_rel, last_name = rel, name
    # Дублируем в legacy-поля: decide_task и старые клиенты смотрят attachment_path.
    if last_rel:
        task.attachment_path = last_rel
        task.attachment_name = last_name
    db.commit()
    return _task_dict(_get_task(db, task_id), user)


def delete_attachment(
    db: Session, user: dict[str, Any], task_id: uuid.UUID, attachment_id: uuid.UUID
) -> dict[str, Any]:
    task = _get_task(db, task_id)
    if task.status != "pending" or not task.assignee_id or str(task.assignee_id) != user["id"]:
        raise HTTPException(status_code=403, detail="Нельзя изменить вложения этой задачи")
    att = db.get(ApprovalTaskAttachment, attachment_id)
    if not att or att.task_id != task.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.flush()
    remaining = list(
        db.scalars(
            select(ApprovalTaskAttachment)
            .where(ApprovalTaskAttachment.task_id == task.id)
            .order_by(ApprovalTaskAttachment.created_at)
        ).all()
    )
    if remaining:
        last = remaining[-1]
        task.attachment_path = last.path
        task.attachment_name = last.name
    else:
        task.attachment_path = None
        task.attachment_name = None
    db.commit()
    return _task_dict(_get_task(db, task_id), user)


def get_attachment_by_id(
    db: Session, user: dict[str, Any], task_id: uuid.UUID, attachment_id: uuid.UUID
) -> tuple[Path, str]:
    from backend.models.orm import ApprovalTaskAttachment

    task = _get_task(db, task_id)
    inst = task.instance
    if not user_can_view_document(db, user, inst.document_type, inst.document_id):
        if inst.document_type == "pr":
            pr = db.get(PurchaseRequisition, inst.document_id)
            if not pr or str(pr.creator_id) != user["id"]:
                if user.get("role") not in {"admin", "management"}:
                    raise HTTPException(status_code=403, detail="Нет доступа")
        elif user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=403, detail="Нет доступа")
    att = db.get(ApprovalTaskAttachment, attachment_id)
    if not att or att.task_id != task.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.name


def get_stamp_path(db: Session, user: dict[str, Any], task_id: uuid.UUID) -> Path:
    task = _get_task(db, task_id)
    inst = task.instance
    if not user_can_view_document(db, user, inst.document_type, inst.document_id):
        if user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=403, detail="Нет доступа")
    if not task.signature_path:
        raise HTTPException(status_code=404, detail="Подпись не прикреплена")
    path = ROOT_DIR / task.signature_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл подписи не найден")
    return path


def get_attachment_path(db: Session, user: dict[str, Any], task_id: uuid.UUID) -> tuple[Path, str]:
    task = _get_task(db, task_id)
    inst = task.instance
    if not user_can_view_document(db, user, inst.document_type, inst.document_id):
        # creator of document
        if inst.document_type == "pr":
            pr = db.get(PurchaseRequisition, inst.document_id)
            if not pr or str(pr.creator_id) != user["id"]:
                if user.get("role") not in {"admin", "management"}:
                    raise HTTPException(status_code=403, detail="Нет доступа")
        elif user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=403, detail="Нет доступа")
    if task.attachment_path:
        path = ROOT_DIR / task.attachment_path
        if path.exists():
            return path, task.attachment_name or path.name
    # Новые вложения лежат в approval_task_attachments — берём последнее.
    atts = list(task.attachments or [])
    if not atts:
        atts = list(
            db.scalars(
                select(ApprovalTaskAttachment)
                .where(ApprovalTaskAttachment.task_id == task.id)
                .order_by(ApprovalTaskAttachment.created_at.desc())
            ).all()
        )
    if atts:
        path = ROOT_DIR / atts[0].path
        if path.exists():
            return path, atts[0].name or path.name
    raise HTTPException(status_code=404, detail="Файл не прикреплён")


def _signature_cell_from_name(name_cell: str | None) -> str | None:
    """В шаблоне PR колонка ПОДПИСЬ — J, в той же строке, что и Ф.И.О. (B19 → J19)."""
    if not name_cell:
        return None
    cell = str(name_cell).strip().upper()
    row = "".join(ch for ch in cell if ch.isdigit())
    return f"J{row}" if row else None


def _ceo_excel_name(db: Session) -> str:
    """ФИО гендира из должности ceo (не путать с инициатором, который грузит скан)."""
    pos = db.scalar(
        select(JobPosition).where(JobPosition.code == "ceo").options(joinedload(JobPosition.default_user))
    )
    holder = _resolve_ceo_holder(db, pos)
    if not holder:
        return ""
    return format_short_name(
        first_name=holder.first_name,
        last_name=holder.last_name,
        display_name=holder.display_name,
    )


def approval_excel_values(db: Session, document_type: str, document_id: uuid.UUID) -> list[dict[str, Any]]:
    inst = latest_instance(db, document_type, document_id)
    if not inst:
        return []
    out = []
    ceo_name_cache: str | None = None
    for task in sorted(inst.tasks, key=lambda t: t.sort_order):
        # Строка «Генеральный директор» в Excel — всегда ФИО держателя должности CEO.
        # Скан загружает офис-менеджер (или старый шаг initiator_ceo_scan) — их ФИО в B31 не пишем.
        if task.step_key in {"office_manager", "initiator_ceo_scan"}:
            if ceo_name_cache is None:
                ceo_name_cache = _ceo_excel_name(db)
            name = ceo_name_cache
        elif task.assignee:
            name = format_short_name(
                first_name=task.assignee.first_name,
                last_name=task.assignee.last_name,
                display_name=task.assignee.display_name,
            )
        else:
            name = ""
        decision = ""
        if task.decision == "approved":
            decision = "APP"
        elif task.decision == "rejected":
            decision = "REJ"
        date_s = ""
        if task.decided_at:
            date_s = fmt_date_ru(task.decided_at)
        # Старые инстансы могли остаться без ячеек после временного отключения блока «Получено».
        name_cell = task.excel_name_cell
        date_cell = task.excel_date_cell
        decision_cell = task.excel_decision_cell
        if task.step_key == "procurement":
            name_cell = name_cell or "B33"
            date_cell = date_cell or "F33"
            decision_cell = decision_cell or "G33"
        title_cell = None
        if name_cell and len(name_cell) >= 2 and name_cell[0] == "B" and name_cell[1:].isdigit():
            title_cell = f"A{name_cell[1:]}"
        excel_title = PR_MID_EXCEL_TITLES.get(task.step_key) or task.title or ""
        out.append(
            {
                "name_cell": name_cell,
                "date_cell": date_cell,
                "decision_cell": decision_cell,
                "title_cell": title_cell,
                "title": excel_title,
                "signature_cell": _signature_cell_from_name(name_cell),
                "name": name,
                "date": date_s,
                "decision": decision,
                "step_key": task.step_key,
                "parallel_group": task.parallel_group,
            }
        )
    return out


def _can_admin_reset_task(task: ApprovalTask, user: dict[str, Any] | None) -> bool:
    if not user or user.get("role") != "admin":
        return False
    if task.status != "approved":
        return False
    instance = task.instance
    if not instance or instance.status == "cancelled":
        return False
    if any(t.status == "revision" for t in (instance.tasks or [])):
        return False
    return True


def _clear_task_files(db: Session, task: ApprovalTask) -> None:
    if task.signature_path:
        remove_file(ROOT_DIR / task.signature_path)
        task.signature_path = None
    if task.attachment_path:
        remove_file(ROOT_DIR / task.attachment_path)
        task.attachment_path = None
        task.attachment_name = None
    for att in list(task.attachments or []):
        if att.path:
            remove_file(ROOT_DIR / att.path)
        db.delete(att)


def _clear_task_decision(db: Session, task: ApprovalTask) -> None:
    _clear_task_files(db, task)
    task.decision = None
    task.comment = None
    task.decided_at = None


def admin_reset_task(
    db: Session,
    user: dict[str, Any],
    task_id: uuid.UUID,
    *,
    comment: str = "",
) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только администратор может снимать подписи")
    task = _get_task(db, task_id)
    if not _can_admin_reset_task(task, user):
        raise HTTPException(status_code=400, detail="Нельзя снять подпись с этого шага")
    instance = task.instance
    if not instance:
        raise HTTPException(status_code=400, detail="Задача без маршрута согласования")

    target_group = task.parallel_group
    admin_note = (comment or "").strip()

    _clear_task_decision(db, task)
    task.status = "pending"
    if task.started_at is None:
        task.started_at = _now()
    if admin_note:
        task.comment = f"Подпись снята администратором: {admin_note}"[:2000]

    for other in instance.tasks:
        if other.id == task.id:
            continue
        if other.parallel_group > target_group and other.status in {
            "pending",
            "needs_assignee",
            "approved",
            "rejected",
        }:
            _clear_task_decision(db, other)
            other.status = "waiting"

    instance.status = "in_progress"
    instance.completed_at = None

    if instance.document_type == "pr" and task.assignee_id:
        pr = db.get(PurchaseRequisition, instance.document_id)
        label = f"PR P-{pr.number}" if pr else "PR"
        notify(
            db,
            user_id=task.assignee_id,
            ntype="approval_pending",
            title=f"{label}: повторное согласование",
            body=f"{task.title} — подпись снята администратором, требуется решение заново.",
            entity_type="pr",
            entity_id=str(instance.document_id),
        )

    db.commit()
    inst = latest_instance(db, instance.document_type, instance.document_id)
    doc_status = "in_approval"
    if inst and inst.status == "approved":
        doc_status = "approved"
    elif inst and inst.status == "rejected":
        doc_status = "rejected"
    return {"instance": instance_dict(inst, user), "document_status": doc_status}
