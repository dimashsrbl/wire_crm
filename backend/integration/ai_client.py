from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

from backend.config import get_settings

_EXPORT_NAME_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,200}\.(xlsx|step|stp|stl|py)$",
    re.IGNORECASE,
)


class AiPlatformClient:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.base_url = self.settings.wiretech_ai_url.rstrip("/")
        self.secret = self.settings.wiretech_integration_secret

    def _headers(self) -> dict[str, str]:
        return {"X-WireTech-Secret": self.secret}

    async def health(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                r = await client.get(f"{self.base_url}/api/integration/health", headers=self._headers())
                if r.status_code == 404:
                    r = await client.get(f"{self.base_url}/api/health")
                body: Any
                try:
                    body = r.json()
                except Exception:
                    body = r.text[:200]
                return {"ok": r.status_code == 200, "status_code": r.status_code, "body": body}
            except Exception:
                return {"ok": False, "error": "AI Platform unreachable"}

    async def list_docs(self) -> list[dict[str, Any]]:
        """Список документов базы знаний AI (публичный /api/documents в open-режиме)."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                r = await client.get(f"{self.base_url}/api/documents", headers=self._headers())
                if r.status_code == 404:
                    # старый контракт
                    r = await client.get(f"{self.base_url}/api/integration/docs", headers=self._headers())
                if r.status_code == 404:
                    return []
                r.raise_for_status()
                data = r.json()
                return data if isinstance(data, list) else data.get("items", [])
            except Exception:
                return []

    async def ask(self, question: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Главный путь CRM → AI: POST /api/integration/ask."""
        payload = {"question": question, "context": context or {}}
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/api/integration/ask",
                    json=payload,
                    headers=self._headers(),
                )
                if r.status_code == 404:
                    # совместимость со старым путём
                    r = await client.post(
                        f"{self.base_url}/api/integration/ai/query",
                        json=payload,
                        headers=self._headers(),
                    )
                if r.status_code == 404:
                    return {
                        "ok": False,
                        "answer": "AI Platform integration endpoint ещё не настроен.",
                        "sources": [],
                    }
                r.raise_for_status()
                data = r.json()
                if isinstance(data, dict):
                    if "answer" not in data and "result" in data:
                        data = {**data, "answer": data.get("result")}
                    data.setdefault("ok", True)
                    data.setdefault("sources", [])
                    return data
                return {"ok": True, "answer": str(data), "sources": []}
            except Exception:
                return {
                    "ok": False,
                    "answer": "AI Platform временно недоступна. Попробуйте позже.",
                    "sources": [],
                }

    async def ask_context(
        self,
        question: str,
        context_text: str,
        *,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Вопрос только по переданному тексту — POST /api/integration/ask-context.

        Без BOM / RAG / CAD. Нужен для «Димаш AI» по текущей странице CRM.
        """
        payload = {
            "question": (question or "").strip(),
            "context_text": (context_text or "").strip(),
            "options": options
            or {
                "bom": False,
                "rag": False,
                "cad": False,
            },
        }
        if not payload["question"]:
            return {"ok": False, "answer": "", "analysis": False, "mode": "context_only"}
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/api/integration/ask-context",
                    json=payload,
                    headers=self._headers(),
                )
                if r.status_code == 404:
                    return {
                        "ok": False,
                        "answer": "AI ask-context ещё не доступен (404).",
                        "analysis": False,
                        "mode": "context_only",
                    }
                r.raise_for_status()
                data = r.json()
                if isinstance(data, dict):
                    if "answer" not in data and "result" in data:
                        data = {**data, "answer": data.get("result")}
                    data.setdefault("ok", True)
                    data.setdefault("analysis", True)
                    data.setdefault("mode", "context_only")
                    data.setdefault("sources", [])
                    return data
                return {
                    "ok": True,
                    "answer": str(data),
                    "analysis": True,
                    "mode": "context_only",
                    "sources": [],
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "answer": f"ask-context недоступен: {exc}",
                    "analysis": False,
                    "mode": "context_only",
                    "sources": [],
                }

    async def ask_crm(self, question: str, *, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Живые данные CRM через AI: POST /api/integration/ask-crm (без BOM/RAG)."""
        q = (question or "").strip()
        if not q:
            return {"ok": False, "answer": "", "analysis": False, "mode": "crm", "tools": []}
        payload: dict[str, Any] = {"question": q}
        if context:
            payload["context"] = context
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/api/integration/ask-crm",
                    json=payload,
                    headers=self._headers(),
                )
                if r.status_code == 404:
                    return {
                        "ok": False,
                        "answer": "AI ask-crm ещё не доступен (404).",
                        "analysis": False,
                        "mode": "crm",
                        "tools": [],
                    }
                r.raise_for_status()
                data = r.json()
                if isinstance(data, dict):
                    if "answer" not in data and "result" in data:
                        data = {**data, "answer": data.get("result")}
                    data.setdefault("ok", True)
                    data.setdefault("analysis", True)
                    data.setdefault("mode", "crm")
                    data.setdefault("tools", [])
                    data.setdefault("sources", [])
                    return data
                return {
                    "ok": True,
                    "answer": str(data),
                    "analysis": True,
                    "mode": "crm",
                    "tools": [],
                    "sources": [],
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "answer": f"ask-crm недоступен: {exc}",
                    "analysis": False,
                    "mode": "crm",
                    "tools": [],
                    "sources": [],
                }

    async def crm_health(self) -> dict[str, Any]:
        """Проверка связи AI ↔ CRM API: GET /api/integration/crm-health."""
        async with httpx.AsyncClient(timeout=20.0) as client:
            try:
                r = await client.get(
                    f"{self.base_url}/api/integration/crm-health",
                    headers=self._headers(),
                )
                if r.status_code == 404:
                    return {"ok": False, "error": "crm-health 404"}
                body: Any
                try:
                    body = r.json()
                except Exception:
                    body = {"raw": r.text[:200]}
                if isinstance(body, dict):
                    body.setdefault("ok", r.status_code == 200)
                    body["status_code"] = r.status_code
                    return body
                return {"ok": r.status_code == 200, "status_code": r.status_code, "body": body}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    async def ask_via_chat(self, content: str) -> dict[str, Any]:
        """Fallback через /api/chats с mode=context_only (если ask-context недоступен)."""
        text = (content or "").strip()
        if not text:
            return {"ok": False, "answer": "", "sources": []}
        try:
            chat = await self.create_chat("CRM · вопрос по странице")
            chat_id = str(chat.get("id") or "")
            if not chat_id:
                return {"ok": False, "answer": "Не удалось создать чат AI", "sources": []}
            async with httpx.AsyncClient(timeout=180.0) as client:
                r = await client.post(
                    f"{self.base_url}/api/chats/{chat_id}/messages",
                    json={
                        "content": text,
                        "mode": "context_only",
                        "disable_bom": True,
                        "disable_rag": True,
                        "disable_cad": True,
                    },
                    headers=self._headers(),
                )
                r.raise_for_status()
                data = r.json()
            messages = data if isinstance(data, list) else data.get("items", [])
            answer = ""
            for msg in reversed(messages or []):
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    answer = str(msg.get("content") or "").strip()
                    break
            return {"ok": bool(answer), "answer": answer, "sources": [], "chat_id": chat_id}
        except Exception as exc:
            return {"ok": False, "answer": f"AI чат недоступен: {exc}", "sources": []}

    async def list_chats(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(f"{self.base_url}/api/chats", headers=self._headers())
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else data.get("items", [])

    async def create_chat(self, title: str = "Виртуальный Димаш") -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                f"{self.base_url}/api/chats",
                json={"title": (title or "Виртуальный Димаш")[:128]},
                headers=self._headers(),
            )
            r.raise_for_status()
            return r.json()

    async def list_chat_messages(self, chat_id: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(
                f"{self.base_url}/api/chats/{chat_id}/messages",
                headers=self._headers(),
            )
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else data.get("items", [])

    async def send_chat_message(
        self,
        chat_id: str,
        content: str,
        files: list[tuple[str, bytes, str]] | None = None,
        *,
        disable_bom: bool = False,
        disable_rag: bool = False,
        disable_cad: bool = False,
        mode: str | None = None,
    ) -> list[dict[str, Any]]:
        """Отправить вопрос (и опционально файлы) в чат AI → история с ответом.

        files: список (filename, content_bytes, content_type) — только для этого чата.

        ВАЖНО: multipart CRM→AI (192.168.10.133:8000) режет FortiGate (File.Upload.HTTP /
        битый HTTP «illegal status line»). Поэтому вложения НЕ шлём multipart —
        извлекаем текст (PDF/Excel/DOCX/TXT) и отправляем обычным JSON.
        """
        from backend.integration.file_text import build_message_with_files

        text = (content or "").strip()
        if files:
            text = build_message_with_files(text, files)
        if not text:
            raise ValueError("Пустое сообщение после обработки файлов")

        payload: dict[str, Any] = {"content": text}
        if mode:
            payload["mode"] = mode
        if disable_bom:
            payload["disable_bom"] = True
        if disable_rag:
            payload["disable_rag"] = True
        if disable_cad:
            payload["disable_cad"] = True

        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.post(
                f"{self.base_url}/api/chats/{chat_id}/messages",
                json=payload,
                headers=self._headers(),
            )
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else data.get("items", [])


    async def list_chat_uploads(self, chat_id: str) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(
                f"{self.base_url}/api/chats/{chat_id}/uploads",
                headers=self._headers(),
            )
            if r.status_code == 404:
                return []
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else data.get("items", [])

    async def cad_generate(self, query: str, chat_id: str | None = None) -> dict[str, Any]:
        """Сгенерировать черновик 3D (STEP/STL) через CadQuery на AI Platform."""
        payload: dict[str, Any] = {"query": (query or "").strip()}
        if chat_id:
            payload["chat_id"] = chat_id
        async with httpx.AsyncClient(timeout=300.0) as client:
            r = await client.post(
                f"{self.base_url}/api/cad/generate",
                json=payload,
                headers=self._headers(),
            )
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, dict) else {"ok": True, "result": str(data)}

    async def download_export(self, filename: str) -> tuple[bytes, str]:
        name = Path(filename or "").name
        if not _EXPORT_NAME_RE.match(name):
            raise ValueError("Недопустимое имя файла экспорта")
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.get(
                f"{self.base_url}/api/exports/{name}",
                headers=self._headers(),
            )
            r.raise_for_status()
            ctype = r.headers.get("content-type") or "application/octet-stream"
            return r.content, ctype
