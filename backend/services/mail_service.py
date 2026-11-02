"""Отправка email: дублирование in-app уведомлений CRM."""

from __future__ import annotations

import logging
import re
import smtplib
import ssl
import threading
from email.message import EmailMessage
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from backend.config import get_settings

logger = logging.getLogger("wiretech.mail")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_valid_email(value: str | None) -> bool:
    text = (value or "").strip()
    return bool(text) and len(text) <= 256 and bool(_EMAIL_RE.match(text))


def normalize_email(value: str | None) -> str | None:
    text = (value or "").strip().lower()
    if not text:
        return None
    if not is_valid_email(text):
        raise ValueError("Некорректный email")
    return text


def mail_enabled() -> bool:
    s = get_settings()
    return bool(s.wiretech_mail_enabled and s.wiretech_smtp_host and s.wiretech_mail_from)


def skip_notification_type(ntype: str) -> bool:
    raw = get_settings().wiretech_mail_skip_types or ""
    skip = {x.strip().lower() for x in raw.split(",") if x.strip()}
    return (ntype or "").strip().lower() in skip


def build_notification_link(entity_type: str | None, entity_id: str | None) -> str | None:
    base = (get_settings().wiretech_public_base_url or "").rstrip("/")
    if not base or not entity_type or not entity_id:
        return None
    et = entity_type.strip().lower()
    eid = str(entity_id).strip()
    if et == "request":
        return f"{base}/#request/{eid}"
    if et in {"pr", "purchase_requisition"}:
        return f"{base}/#pr/{eid}"
    if et == "ncr":
        return f"{base}/#ncr/{eid}"
    if et == "project":
        return f"{base}/#project/{eid}"
    if et == "ecp":
        return f"{base}/#ecp/{eid}"
    if et == "devcon":
        return f"{base}/#devcon/{eid}"
    if et == "meeting":
        return f"{base}/#meeting/{eid}"
    if et == "notification":
        return f"{base}/#notifications"
    return f"{base}/#notifications"


def render_notification_email(
    *,
    title: str,
    body: str = "",
    ntype: str = "",
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> tuple[str, str, str]:
    """subject, text, html"""
    subject = f"WireFlow: {(title or 'Уведомление').strip()}"[:180]
    link = build_notification_link(entity_type, entity_id)
    lines = [
        (title or "Уведомление").strip(),
        "",
        (body or "").strip(),
    ]
    if link:
        lines += ["", f"Открыть в WireFlow: {link}"]
    lines += ["", "—", "Это письмо отправлено автоматически. Отвечать на него не нужно."]
    text = "\n".join(x for x in lines if x is not None).strip() + "\n"

    body_html = (body or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
    title_html = (title or "Уведомление").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    link_html = (
        f'<p style="margin:16px 0 0"><a href="{link}" style="color:#0a84ff">Открыть в WireFlow</a></p>'
        if link
        else ""
    )
    html = f"""<!DOCTYPE html>
<html><body style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1a2332;line-height:1.45">
  <div style="max-width:560px;margin:0 auto;padding:20px;border:1px solid #dde3ec;border-radius:10px">
    <p style="margin:0 0 4px;font-size:12px;color:#8b97a8;text-transform:uppercase;letter-spacing:.04em">WireFlow</p>
    <h1 style="margin:0 0 12px;font-size:18px">{title_html}</h1>
    <div style="color:#5c6b7f">{body_html or "—"}</div>
    {link_html}
    <p style="margin:20px 0 0;font-size:12px;color:#8b97a8">Автоматическое уведомление · тип {ntype or "—"}</p>
  </div>
</body></html>"""
    return subject, text, html


def send_email(
    *,
    to_addr: str,
    subject: str,
    text: str,
    html: str | None = None,
) -> None:
    settings = get_settings()
    if not mail_enabled():
        raise RuntimeError("Почта отключена или не настроена (WIRETECH_MAIL_*)")
    if not is_valid_email(to_addr):
        raise ValueError(f"Некорректный получатель: {to_addr}")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.wiretech_mail_from
    msg["To"] = to_addr.strip()
    if settings.wiretech_mail_reply_to:
        msg["Reply-To"] = settings.wiretech_mail_reply_to
    msg.set_content(text or subject)
    if html:
        msg.add_alternative(html, subtype="html")

    host = settings.wiretech_smtp_host
    port = int(settings.wiretech_smtp_port)
    user = (settings.wiretech_smtp_user or "").strip()
    password = (settings.wiretech_smtp_password or "").replace(" ", "")
    timeout = float(settings.wiretech_smtp_timeout_seconds)

    if settings.wiretech_smtp_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as smtp:
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
        return

    with smtplib.SMTP(host, port, timeout=timeout) as smtp:
        smtp.ehlo()
        if settings.wiretech_smtp_tls:
            context = ssl.create_default_context()
            smtp.starttls(context=context)
            smtp.ehlo()
        if user:
            smtp.login(user, password)
        smtp.send_message(msg)


def _send_in_background(**kwargs: Any) -> None:
    def _run() -> None:
        try:
            send_email(**kwargs)
        except Exception:
            logger.exception(
                "Не удалось отправить email to=%s subject=%s",
                kwargs.get("to_addr"),
                kwargs.get("subject"),
            )

    threading.Thread(target=_run, name="wiretech-mail", daemon=True).start()


def queue_notification_email(
    db: Session,
    *,
    to_addr: str,
    title: str,
    body: str = "",
    ntype: str = "",
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> None:
    """Поставить письмо в очередь сессии — отправится после commit."""
    if not mail_enabled() or not is_valid_email(to_addr):
        return
    if skip_notification_type(ntype):
        return
    subject, text, html = render_notification_email(
        title=title,
        body=body,
        ntype=ntype,
        entity_type=entity_type,
        entity_id=entity_id,
    )
    queue: list[dict[str, Any]] = db.info.setdefault("mail_queue", [])
    queue.append({"to_addr": to_addr.strip(), "subject": subject, "text": text, "html": html})


@event.listens_for(Session, "after_commit")
def _mail_after_commit(session: Session) -> None:
    queue = session.info.pop("mail_queue", None) or []
    for item in queue:
        _send_in_background(**item)


@event.listens_for(Session, "after_rollback")
def _mail_after_rollback(session: Session) -> None:
    session.info.pop("mail_queue", None)
