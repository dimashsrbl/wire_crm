from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.config import ROOT_DIR, get_settings
from backend.models.orm import (
    ApprovalInstance,
    ApprovalTask,
    ChatChannel,
    ChatMember,
    ChatMessage,
    ChatMessageAttachment,
    DrawingApproval,
    DrawingRequest,
    DrApproval,
    DrRequest,
    MrApproval,
    MrRequest,
    NcrReport,
    Project,
    ProjectMember,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    RedLineApproval,
    RedLineRequest,
    Request,
    RequestWatcher,
    ReworkApproval,
    ReworkRequest,
    TsRequest,
    AckSheet,
    AckSigner,
    EcpRequest,
    DevconRequest,
    TransferAct,
    TransferActApproval,
    User,
)
from backend.access import can_view_project
from backend.services import ncr_service as ncrs
from backend.services import pr_service as prs
from backend.services.notification_service import notify
from backend.services.profile_service import avatar_url_for
from backend.upload_security import DOCUMENT_UPLOAD_SUFFIXES, remove_file, save_validated_upload

CHAT_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
CHAT_ATTACHMENT_MAX_FILES = 10
CHAT_ATTACHMENT_SUFFIXES = set(DOCUMENT_UPLOAD_SUFFIXES) | {".txt", ".csv", ".zip"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def unread_count_for_member(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID, member: ChatMember | None) -> int:
    """Messages from others after last_read_at (or joined_at if never read)."""
    since = None
    if member and member.last_read_at:
        since = member.last_read_at
    elif member and member.joined_at:
        since = member.joined_at
    q = select(func.count()).select_from(ChatMessage).where(
        ChatMessage.channel_id == channel_id,
        ChatMessage.author_id != user_id,
    )
    if since is not None:
        q = q.where(ChatMessage.created_at > since)
    return int(db.scalar(q) or 0)


def channel_to_dict(ch: ChatChannel, db: Session, user_id: uuid.UUID | None = None) -> dict[str, Any]:
    member_count = db.scalar(
        select(func.count()).select_from(ChatMember).where(ChatMember.channel_id == ch.id)
    ) or 0
    unread = 0
    if user_id is not None:
        member = db.scalar(
            select(ChatMember).where(ChatMember.channel_id == ch.id, ChatMember.user_id == user_id)
        )
        # Без членства не считаем «непрочитанным» всё подряд (важно для admin-обзора всех чатов).
        if member:
            unread = unread_count_for_member(db, ch.id, user_id, member)
    member_names: list[str] = []
    display_name = ch.name
    if ch.type == "dm":
        rows = db.execute(
            select(User.id, User.display_name, User.first_name, User.last_name, User.login)
            .join(ChatMember, ChatMember.user_id == User.id)
            .where(ChatMember.channel_id == ch.id)
        ).all()
        for uid, disp, first_name, last_name, login in rows:
            label = " ".join(x for x in [last_name, first_name] if x).strip() or disp or login
            if label:
                member_names.append(str(label))
            if user_id is not None and uid != user_id and label:
                display_name = str(label)
    return {
        "id": str(ch.id),
        "type": ch.type,
        "name": display_name,
        "department_id": str(ch.department_id) if ch.department_id else None,
        "request_id": str(ch.request_id) if ch.request_id else None,
        "entity_type": ch.entity_type or ("request" if ch.request_id else None),
        "entity_id": str(ch.entity_id or ch.request_id) if (ch.entity_id or ch.request_id) else None,
        "is_archived": bool(ch.is_archived),
        "created_at": ch.created_at.isoformat() if ch.created_at else None,
        "member_count": int(member_count),
        "member_names": member_names,
        "unread": unread,
    }


def _attachment_dict(att: ChatMessageAttachment) -> dict[str, Any]:
    return {
        "id": str(att.id),
        "name": att.name,
        "size": int(att.size or 0),
        "created_at": att.created_at.isoformat() if att.created_at else None,
    }


def message_to_dict(msg: ChatMessage, author: User | None = None) -> dict[str, Any]:
    dept_name = author.department.name if author and author.department else None
    atts = getattr(msg, "attachments", None) or []
    return {
        "id": str(msg.id),
        "channel_id": str(msg.channel_id),
        "author_id": str(msg.author_id),
        "author_name": author.display_name if author else None,
        "author_job_title": author.job_title if author and author.job_title else None,
        "author_department": dept_name,
        "author_avatar_url": avatar_url_for(author),
        "body": msg.body,
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
        "edited_at": msg.edited_at.isoformat() if msg.edited_at else None,
        "attachments": [_attachment_dict(a) for a in atts],
    }


def ensure_member(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID) -> None:
    exists = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == user_id)
    )
    if not exists:
        db.add(ChatMember(channel_id=channel_id, user_id=user_id, last_read_at=_now()))
        db.flush()


def _request_channel_name(row: Request) -> str:
    return f"Заявка {row.number}"


def _pr_channel_name(row: PurchaseRequisition) -> str:
    return row.request_no or f"P-{row.number}"


def _ncr_channel_name(row: NcrReport) -> str:
    return row.display_number or f"NCR {row.id}"


def _dwg_channel_name(row: DrawingRequest) -> str:
    return row.number or f"DWG {row.id}"


def _rw_channel_name(row: ReworkRequest) -> str:
    return row.number or f"RW {row.id}"


def _request_member_ids(db: Session, row: Request) -> list[uuid.UUID]:
    ids = {row.initiator_id}
    if row.head_id:
        ids.add(row.head_id)
    if row.assignee_id:
        ids.add(row.assignee_id)
    watcher_ids = db.scalars(select(RequestWatcher.user_id).where(RequestWatcher.request_id == row.id)).all()
    ids.update(watcher_ids)
    return list(ids)


def _pr_member_ids(db: Session, row: PurchaseRequisition) -> list[uuid.UUID]:
    ids = {row.creator_id}
    if row.direct_manager_id:
        ids.add(row.direct_manager_id)
    task_ids = db.scalars(
        select(ApprovalTask.assignee_id)
        .join(ApprovalInstance, ApprovalTask.instance_id == ApprovalInstance.id)
        .where(ApprovalInstance.document_type == "pr", ApprovalInstance.document_id == row.id)
    ).all()
    for uid in task_ids:
        if uid:
            ids.add(uid)
    logistic_ids = db.scalars(
        select(PurchaseRequisitionLine.logistics_assignee_id).where(
            PurchaseRequisitionLine.requisition_id == row.id,
            PurchaseRequisitionLine.logistics_assignee_id.is_not(None),
        )
    ).all()
    ids.update(uid for uid in logistic_ids if uid)
    return list(ids)


def _ncr_member_ids(db: Session, row: NcrReport) -> list[uuid.UUID]:
    from backend.services.ncr_service import _active_tech_ids

    ids = {row.creator_id, row.closer_id}
    if row.tech_assignee_id:
        ids.add(row.tech_assignee_id)
    ids.update(_active_tech_ids(db))
    return [uid for uid in ids if uid]


def _dwg_member_ids(db: Session, row: DrawingRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    if row.lead_id:
        ids.add(row.lead_id)
    if row.tech_id:
        ids.add(row.tech_id)
    if row.configurator_id:
        ids.add(row.configurator_id)
    for uid in db.scalars(select(DrawingApproval.user_id).where(DrawingApproval.drawing_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _rw_member_ids(db: Session, row: ReworkRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    for attr in ("otk_head_id", "qc_engineer_id", "pm_id", "tech_dir_id", "workshop_id", "master_id"):
        uid = getattr(row, attr, None)
        if uid:
            ids.add(uid)
    for uid in db.scalars(select(ReworkApproval.user_id).where(ReworkApproval.rework_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _mr_channel_name(row: MrRequest) -> str:
    return row.number or "ПЗ"


def _mr_member_ids(db: Session, row: MrRequest) -> list[uuid.UUID]:
    ids = {row.creator_id, row.assignee_id}
    for uid in db.scalars(select(MrApproval.user_id).where(MrApproval.mr_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _dr_channel_name(row: DrRequest) -> str:
    return row.number or "ЗР КТД"


def _dr_member_ids(db: Session, row: DrRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    for attr in ("lead_designer_id", "responsible_designer_id"):
        uid = getattr(row, attr, None)
        if uid:
            ids.add(uid)
    for uid in db.scalars(select(DrApproval.user_id).where(DrApproval.dr_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _project_channel_name(row: Project) -> str:
    return row.code or row.name


def _project_member_ids(db: Session, row: Project) -> list[uuid.UUID]:
    ids = {row.owner_user_id, row.created_by}
    member_ids = db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == row.id)).all()
    ids.update(member_ids)
    return list(ids)


def _ts_channel_name(row: TsRequest) -> str:
    return f"Техподдержка {row.number}"


def _ts_member_ids(db: Session, row: TsRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    if row.admin_id:
        ids.add(row.admin_id)
    for admin in db.scalars(select(User.id).where(User.role == "admin", User.is_active.is_(True))).all():
        ids.add(admin)
    return list(ids)


def _ack_channel_name(row: AckSheet) -> str:
    return row.number or "Лист ознакомления"


def _ack_member_ids(db: Session, row: AckSheet) -> list[uuid.UUID]:
    ids = {row.creator_id}
    for uid in db.scalars(select(AckSigner.user_id).where(AckSigner.sheet_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _ecp_channel_name(row: EcpRequest) -> str:
    return row.number or "ECP"


def _devcon_channel_name(row: DevconRequest) -> str:
    title = (row.project_name or row.part_description or "").strip()
    return f"{row.number}" + (f" · {title}" if title else "")


def _ta_channel_name(row: TransferAct) -> str:
    return row.number or "Акт"


def _ta_member_ids(row: TransferAct) -> list[uuid.UUID]:
    ids = [row.creator_id]
    if row.workshop_user_id:
        ids.append(row.workshop_user_id)
    for a in row.approvals or []:
        if a.user_id:
            ids.append(a.user_id)
    seen: set[uuid.UUID] = set()
    out: list[uuid.UUID] = []
    for uid in ids:
        if uid and uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def _devcon_member_ids(row: DevconRequest) -> list[uuid.UUID]:
    ids = [row.creator_id]
    for step in ("tech_dir", "pm", "workshop", "industrial", "design", "procurement", "qc"):
        uid = getattr(row, f"{step}_id", None)
        if uid:
            ids.append(uid)
    seen: set[uuid.UUID] = set()
    out: list[uuid.UUID] = []
    for uid in ids:
        if uid and uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def _ecp_member_ids(row: EcpRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    for uid in (row.quality_id, row.warehouse_id, row.procurement_id, row.pm_id, row.tech_dir_id):
        if uid:
            ids.add(uid)
    return list(ids)


def _redline_channel_name(row: RedLineRequest) -> str:
    return row.number or f"RL {row.id}"


def _redline_member_ids(db: Session, row: RedLineRequest) -> list[uuid.UUID]:
    ids = {row.creator_id}
    if row.lead_id:
        ids.add(row.lead_id)
    if row.configurator_id:
        ids.add(row.configurator_id)
    for uid in db.scalars(select(RedLineApproval.user_id).where(RedLineApproval.redline_id == row.id)).all():
        if uid:
            ids.add(uid)
    return list(ids)


def _get_entity_channel(db: Session, entity_type: str, entity_id: uuid.UUID) -> ChatChannel | None:
    if entity_type == "request":
        return db.scalar(
            select(ChatChannel).where(
                ((ChatChannel.entity_type == "request") & (ChatChannel.entity_id == entity_id))
                | (ChatChannel.request_id == entity_id)
            )
        )
    return db.scalar(select(ChatChannel).where(ChatChannel.entity_type == entity_type, ChatChannel.entity_id == entity_id))


def ensure_entity_channel(db: Session, entity_type: str, entity_id: uuid.UUID) -> ChatChannel:
    if entity_type == "request":
        row = db.get(Request, entity_id)
        if not row:
            raise ValueError("Request not found")
        name = _request_channel_name(row)
        member_ids = _request_member_ids(db, row)
        archived = row.status in {"closed", "rejected"}
    elif entity_type == "pr":
        row = db.get(PurchaseRequisition, entity_id)
        if not row:
            raise ValueError("PR not found")
        name = _pr_channel_name(row)
        member_ids = _pr_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "ncr":
        row = db.get(NcrReport, entity_id)
        if not row:
            raise ValueError("NCR not found")
        name = _ncr_channel_name(row)
        member_ids = _ncr_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "dwg":
        row = db.get(DrawingRequest, entity_id)
        if not row:
            raise ValueError("Drawing not found")
        name = _dwg_channel_name(row)
        member_ids = _dwg_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "rw":
        row = db.get(ReworkRequest, entity_id)
        if not row:
            raise ValueError("Rework not found")
        name = _rw_channel_name(row)
        member_ids = _rw_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "mr":
        row = db.get(MrRequest, entity_id)
        if not row:
            raise ValueError("MR not found")
        name = _mr_channel_name(row)
        member_ids = _mr_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "dr":
        row = db.get(DrRequest, entity_id)
        if not row:
            raise ValueError("DR not found")
        name = _dr_channel_name(row)
        member_ids = _dr_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "project":
        row = db.get(Project, entity_id)
        if not row:
            raise ValueError("Project not found")
        name = _project_channel_name(row)
        member_ids = _project_member_ids(db, row)
        archived = row.status == "archived"
    elif entity_type == "ts":
        row = db.get(TsRequest, entity_id)
        if not row:
            raise ValueError("TS request not found")
        name = _ts_channel_name(row)
        member_ids = _ts_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "ack":
        row = db.get(AckSheet, entity_id)
        if not row:
            raise ValueError("Ack sheet not found")
        name = _ack_channel_name(row)
        member_ids = _ack_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "redline":
        row = db.get(RedLineRequest, entity_id)
        if not row:
            raise ValueError("Red Line not found")
        name = _redline_channel_name(row)
        member_ids = _redline_member_ids(db, row)
        archived = row.status == "closed"
    elif entity_type == "ecp":
        row = db.get(EcpRequest, entity_id)
        if not row:
            raise ValueError("ECP not found")
        name = _ecp_channel_name(row)
        member_ids = _ecp_member_ids(row)
        archived = row.status in {"approved", "rejected"}
    elif entity_type == "devcon":
        row = db.get(DevconRequest, entity_id)
        if not row:
            raise ValueError("DEV-CON not found")
        name = _devcon_channel_name(row)
        member_ids = _devcon_member_ids(row)
        archived = row.status in {"approved", "rejected"}
    elif entity_type == "ta":
        row = db.scalars(
            select(TransferAct)
            .where(TransferAct.id == entity_id)
            .options(selectinload(TransferAct.approvals))
        ).first()
        if not row:
            raise ValueError("Transfer act not found")
        name = _ta_channel_name(row)
        member_ids = _ta_member_ids(row)
        archived = row.status == "closed"
    else:
        raise ValueError("Unsupported entity type")

    ch = _get_entity_channel(db, entity_type, entity_id)
    if not ch:
        ch = ChatChannel(
            type=entity_type,
            name=name[:128],
            request_id=entity_id if entity_type == "request" else None,
            entity_type=entity_type,
            entity_id=entity_id,
            is_archived=archived,
        )
        db.add(ch)
        db.flush()
    else:
        ch.type = entity_type
        ch.name = name[:128]
        ch.entity_type = entity_type
        ch.entity_id = entity_id
        ch.is_archived = archived
        if entity_type == "request" and not ch.request_id:
            ch.request_id = entity_id
    for uid in set(member_ids):
        ensure_member(db, ch.id, uid)
    db.flush()
    return ch


def user_can_access_entity_chat(db: Session, entity_type: str, entity_id: uuid.UUID, user: dict[str, Any]) -> bool:
    if entity_type == "request":
        from backend.services import request_service as rs

        row = db.get(Request, entity_id)
        if not row:
            return False
        try:
            rs.require_request_access(db, user, row)
            return True
        except Exception:
            return False
    if entity_type == "pr":
        row = db.get(PurchaseRequisition, entity_id)
        return bool(row and prs._can_view(db, user, row))
    if entity_type == "ncr":
        row = db.get(NcrReport, entity_id)
        return bool(row and ncrs._can_view(db, user, row))
    if entity_type == "dwg":
        from backend.services import dwg_service as dwgs

        row = db.get(DrawingRequest, entity_id)
        return bool(row and dwgs._can_view(db, user, row))
    if entity_type == "rw":
        from backend.services import rw_service as rws

        row = db.get(ReworkRequest, entity_id)
        return bool(row and rws._can_view(db, user, row))
    if entity_type == "mr":
        from backend.services import mr_service as mrs

        row = db.get(MrRequest, entity_id)
        return bool(row and mrs._can_view(db, user, row))
    if entity_type == "dr":
        from backend.services import dr_service as drs

        row = db.get(DrRequest, entity_id)
        return bool(row and drs._can_view(db, user, row))
    if entity_type == "project":
        row = db.get(Project, entity_id)
        return bool(row and can_view_project(db, user, row))
    if entity_type == "ts":
        from backend.services import ts_service as tss

        row = db.get(TsRequest, entity_id)
        return bool(row and tss._can_view_row(user, row))
    if entity_type == "ack":
        from backend.services import ack_service as acks

        row = db.get(AckSheet, entity_id)
        return bool(row and acks._can_view(db, user, row))
    if entity_type == "redline":
        from backend.services import redline_service as rls

        row = db.get(RedLineRequest, entity_id)
        return bool(row and rls._can_view(db, user, row))
    if entity_type == "ecp":
        from backend.services import ecp_service as ecps

        row = db.get(EcpRequest, entity_id)
        if not row:
            return False
        try:
            ecps._require_view(db, user, row)
        except HTTPException:
            return False
        return True
    if entity_type == "devcon":
        from backend.services import devcon_service as devcons

        row = db.get(DevconRequest, entity_id)
        if not row:
            return False
        try:
            devcons._require_view(db, user, row)
        except HTTPException:
            return False
        return True
    if entity_type == "ta":
        from backend.services import transfer_act_service as tas

        row = db.get(TransferAct, entity_id)
        return bool(row and tas._can_view(db, user, row))
    return False


def user_can_post_entity_channel(db: Session, channel: ChatChannel, user: dict[str, Any]) -> bool:
    if channel.entity_type != "ts" or not channel.entity_id:
        return True
    row = db.get(TsRequest, channel.entity_id)
    if not row:
        return False
    from backend.services import ts_service as tss

    return tss.can_chat_ts(user, row)


def get_or_create_dm(db: Session, user_a: uuid.UUID, user_b: uuid.UUID) -> ChatChannel:
    both_members = (
        select(ChatMember.channel_id)
        .where(ChatMember.user_id.in_([user_a, user_b]))
        .group_by(ChatMember.channel_id)
        .having(func.count(func.distinct(ChatMember.user_id)) == 2)
    )
    member_count = (
        select(func.count())
        .select_from(ChatMember)
        .where(ChatMember.channel_id == ChatChannel.id)
        .correlate(ChatChannel)
        .scalar_subquery()
    )
    existing = db.scalars(
        select(ChatChannel)
        .where(
            ChatChannel.type == "dm",
            ChatChannel.id.in_(both_members),
            member_count == 2,
        )
        .options(selectinload(ChatChannel.members))
        .limit(1)
    ).first()
    if existing:
        return existing

    u1 = db.get(User, user_a)
    u2 = db.get(User, user_b)
    name = f"DM: {u1.display_name if u1 else user_a} & {u2.display_name if u2 else user_b}"
    ch = ChatChannel(type="dm", name=name)
    db.add(ch)
    db.flush()
    now = _now()
    db.add(ChatMember(channel_id=ch.id, user_id=user_a, last_read_at=now))
    db.add(ChatMember(channel_id=ch.id, user_id=user_b, last_read_at=now))
    db.flush()
    return ch


def create_request_channel(db: Session, request_id: uuid.UUID, number: str, member_ids: list[uuid.UUID]) -> ChatChannel:
    ch = ensure_entity_channel(db, "request", request_id)
    if not ch.name:
        ch.name = f"Заявка {number}"[:128]
    for uid in set(member_ids):
        ensure_member(db, ch.id, uid)
    db.flush()
    return ch


def list_user_channels(db: Session, user_id: uuid.UUID, *, role: str | None = None) -> list[dict[str, Any]]:
    """Каналы пользователя. Admin видит вообще все чаты (PR, заявки, DM, отделы)."""
    if role == "admin":
        channels = db.scalars(select(ChatChannel).order_by(ChatChannel.name)).all()
    else:
        member_rows = db.scalars(select(ChatMember).where(ChatMember.user_id == user_id)).all()
        channel_ids = [m.channel_id for m in member_rows]
        if not channel_ids:
            return []
        channels = db.scalars(select(ChatChannel).where(ChatChannel.id.in_(channel_ids))).all()
    items = [channel_to_dict(ch, db, user_id) for ch in channels]
    items.sort(key=lambda c: (-(c.get("unread") or 0), (c.get("name") or "").lower()))
    return items


def mark_channel_read(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID, *, role: str | None = None) -> dict[str, Any]:
    member = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == user_id)
    )
    if not member:
        ch = db.get(ChatChannel, channel_id)
        if not ch:
            return {"ok": False, "unread": 0}
        # Публичные + admin может «войти» в любой канал при открытии.
        can_join = ch.type in {"general", "department"} or role == "admin"
        if can_join:
            member = ChatMember(channel_id=channel_id, user_id=user_id, last_read_at=_now())
            db.add(member)
            db.flush()
        else:
            return {"ok": False, "unread": 0}
    else:
        member.last_read_at = _now()
        db.flush()
    return {"ok": True, "unread": 0}


def post_message(
    db: Session,
    channel_id: uuid.UUID,
    author_id: uuid.UUID,
    body: str,
    *,
    allow_empty: bool = False,
) -> ChatMessage:
    ch = db.get(ChatChannel, channel_id)
    if not ch:
        raise ValueError("Channel not found")
    if ch.is_archived:
        raise ValueError("Channel archived")
    text = (body or "").strip()
    if not text and not allow_empty:
        raise ValueError("Пустое сообщение")
    if len(text) > 10_000:
        raise ValueError("Сообщение слишком длинное")
    msg = ChatMessage(channel_id=channel_id, author_id=author_id, body=text)
    db.add(msg)
    # Author has "seen" their own send
    member = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == author_id)
    )
    if member:
        member.last_read_at = _now()
    db.flush()
    member_ids = db.scalars(select(ChatMember.user_id).where(ChatMember.channel_id == channel_id)).all()
    preview = text[:200] if text else "📎 файл"
    for uid in member_ids:
        if uid == author_id:
            continue
        notify(
            db,
            user_id=uid,
            ntype="chat.message",
            title=ch.name,
            body=preview,
            entity_type="chat",
            entity_id=str(channel_id),
        )
    return msg


def list_messages(
    db: Session,
    channel_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
    *,
    before: datetime | None = None,
) -> list[dict[str, Any]]:
    """Вернуть сообщения в хронологическом порядке (старые → новые).

    По умолчанию — последние `limit` сообщений.
    `before` — загрузить порцию строго старше указанного времени (история вверх).
    `offset` оставлен для совместимости: пропускает N самых новых (без `before`).
    """
    q = (
        select(ChatMessage)
        .where(ChatMessage.channel_id == channel_id)
        .options(selectinload(ChatMessage.attachments))
    )
    if before is not None:
        q = q.where(ChatMessage.created_at < before)
        rows = list(
            db.scalars(q.order_by(ChatMessage.created_at.desc()).limit(limit)).all()
        )
        rows.reverse()
    else:
        rows = list(
            db.scalars(
                q.order_by(ChatMessage.created_at.desc()).offset(offset).limit(limit)
            ).all()
        )
        rows.reverse()

    result = []
    for msg in rows:
        author = db.get(User, msg.author_id)
        if author and author.department_id and not author.department:
            db.refresh(author, ["department"])
        result.append(message_to_dict(msg, author))
    return result


def _chat_attachment_dir(channel_id: uuid.UUID, message_id: uuid.UUID) -> Path:
    base = get_settings().attachments_path / "chat" / str(channel_id) / str(message_id)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _get_channel_message(db: Session, channel_id: uuid.UUID, message_id: uuid.UUID) -> ChatMessage:
    msg = db.scalar(
        select(ChatMessage)
        .where(ChatMessage.id == message_id, ChatMessage.channel_id == channel_id)
        .options(selectinload(ChatMessage.attachments))
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    return msg


def upload_message_attachments(
    db: Session,
    user: dict[str, Any],
    channel_id: uuid.UUID,
    message_id: uuid.UUID,
    files: list[UploadFile],
) -> dict[str, Any]:
    ch = db.get(ChatChannel, channel_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Канал не найден")
    if ch.is_archived:
        raise HTTPException(status_code=409, detail="Канал в архиве")
    msg = _get_channel_message(db, channel_id, message_id)
    uid = uuid.UUID(user["id"])
    if msg.author_id != uid and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Добавлять файлы может только автор сообщения")
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не переданы")
    if len(files) > CHAT_ATTACHMENT_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {CHAT_ATTACHMENT_MAX_FILES} файлов за раз")
    dest = _chat_attachment_dir(channel_id, msg.id)
    for file in files:
        path, original_name, _mime, size = save_validated_upload(file, dest, max_bytes=CHAT_ATTACHMENT_MAX_BYTES)
        if path.suffix.lower() not in CHAT_ATTACHMENT_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail="Допустимы PNG/JPEG/WebP/GIF, PDF, Office, txt/csv или zip")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        db.add(
            ChatMessageAttachment(
                message_id=msg.id,
                uploaded_by_id=uid,
                path=rel,
                name=(original_name or path.name)[:256],
                size=int(size or 0),
            )
        )
    db.flush()
    refreshed = _get_channel_message(db, channel_id, message_id)
    author = db.get(User, refreshed.author_id)
    if author and author.department_id and not author.department:
        db.refresh(author, ["department"])
    return message_to_dict(refreshed, author)


def get_message_attachment(
    db: Session,
    user: dict[str, Any],
    channel_id: uuid.UUID,
    message_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> tuple[Path, str]:
    msg = _get_channel_message(db, channel_id, message_id)
    att = db.get(ChatMessageAttachment, attachment_id)
    if not att or att.message_id != msg.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.name


def user_can_access_channel(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID, role: str) -> bool:
    if role == "admin":
        return db.get(ChatChannel, channel_id) is not None
    if role == "management":
        ch = db.get(ChatChannel, channel_id)
        if ch and ch.type in {"general", "department"}:
            return True
    row = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == user_id)
    )
    if row:
        return True
    ch = db.get(ChatChannel, channel_id)
    if ch and ch.type == "general":
        return True
    if ch and ch.type == "department" and role == "management":
        return True
    return False
