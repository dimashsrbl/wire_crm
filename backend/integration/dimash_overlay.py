"""Локальные сообщения Dimash (разбор файлов) и память вложений чата."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import get_settings

OVERLAY_DIR_NAME = "dimash_overlays"
CHAT_FILES_DIR_NAME = "dimash_chat_files"
MAX_STORED_FILE_CHARS = 400_000


def _safe_id(chat_id: str) -> str:
    return "".join(ch for ch in (chat_id or "") if ch.isalnum() or ch in "-_")[:80] or "unknown"


def _base_data_dir() -> Path:
    return get_settings().attachments_path.parent


def _overlay_dir() -> Path:
    path = _base_data_dir() / OVERLAY_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _overlay_path(chat_id: str) -> Path:
    return _overlay_dir() / f"{_safe_id(chat_id)}.json"


def _chat_files_dir(chat_id: str) -> Path:
    path = _base_data_dir() / CHAT_FILES_DIR_NAME / _safe_id(chat_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _manifest_path(chat_id: str) -> Path:
    return _chat_files_dir(chat_id) / "manifest.json"


def load_overlays(chat_id: str) -> list[dict[str, Any]]:
    path = _overlay_path(chat_id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def append_exchange(chat_id: str, user_content: str, assistant_content: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    items = load_overlays(chat_id)
    items.append(
        {
            "id": str(uuid.uuid4()),
            "chat_id": chat_id,
            "role": "user",
            "content": user_content,
            "created_at": now,
            "source": "crm_file_qa",
        }
    )
    items.append(
        {
            "id": str(uuid.uuid4()),
            "chat_id": chat_id,
            "role": "assistant",
            "content": assistant_content,
            "created_at": now,
            "source": "crm_file_qa",
        }
    )
    _overlay_path(chat_id).write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _msg_sort_key(msg: dict[str, Any]) -> tuple:
    ts = str(msg.get("created_at") or "")
    return (ts, str(msg.get("id") or ""))


def merge_messages(ai_messages: list[dict[str, Any]] | None, chat_id: str) -> list[dict[str, Any]]:
    base = [m for m in (ai_messages or []) if isinstance(m, dict)]
    overlays = load_overlays(chat_id)
    if not overlays:
        return base
    merged = base + overlays
    # Хронология: AI + локальные ответы по файлам вперемешку по времени
    try:
        return sorted(merged, key=_msg_sort_key)
    except Exception:
        return merged


def load_chat_file_manifest(chat_id: str) -> list[dict[str, Any]]:
    path = _manifest_path(chat_id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("files") if isinstance(data, dict) else data
        return [x for x in (items or []) if isinstance(x, dict) and x.get("name")]
    except Exception:
        return []


def load_chat_file_texts(chat_id: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in load_chat_file_manifest(chat_id):
        name = Path(str(item.get("name") or "file")).name
        text = item.get("text")
        if isinstance(text, str):
            out[name] = text
        else:
            out[name] = ""
    return out


def list_chat_files_meta(chat_id: str) -> list[dict[str, Any]]:
    """Список файлов чата для UI (как uploads AI Platform)."""
    out: list[dict[str, Any]] = []
    for item in load_chat_file_manifest(chat_id):
        name = Path(str(item.get("name") or "file")).name
        out.append(
            {
                "filename": name,
                "name": name,
                "original_name": name,
                "mime": item.get("mime") or "",
                "source": "crm",
                "saved_at": item.get("saved_at"),
                "chars": len(item.get("text") or ""),
            }
        )
    return out


def save_chat_files(
    chat_id: str,
    *,
    extracted: dict[str, str],
    mime_by_name: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Дописать/обновить извлечённые тексты файлов в памяти чата."""
    mime_by_name = mime_by_name or {}
    existing = {Path(str(x.get("name"))).name: x for x in load_chat_file_manifest(chat_id)}
    now = datetime.now(timezone.utc).isoformat()
    for raw_name, text in (extracted or {}).items():
        name = Path(raw_name or "file").name
        body = (text or "")[:MAX_STORED_FILE_CHARS]
        prev = existing.get(name) or {}
        existing[name] = {
            "name": name,
            "mime": mime_by_name.get(name) or prev.get("mime") or "",
            "text": body,
            "saved_at": now,
            "chars": len(body),
        }
    files = list(existing.values())
    _manifest_path(chat_id).write_text(
        json.dumps({"files": files, "updated_at": now}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return files


def clear_chat_files(chat_id: str) -> None:
    path = _manifest_path(chat_id)
    if path.is_file():
        path.unlink(missing_ok=True)
