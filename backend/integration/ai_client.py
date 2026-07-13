from __future__ import annotations

from typing import Any

import httpx

from backend.config import get_settings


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
                return {"ok": r.status_code == 200, "status_code": r.status_code, "body": r.text[:200]}
            except Exception as e:
                return {"ok": False, "error": str(e)}

    async def list_docs(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                r = await client.get(f"{self.base_url}/api/integration/docs", headers=self._headers())
                if r.status_code == 404:
                    return []
                r.raise_for_status()
                data = r.json()
                return data if isinstance(data, list) else data.get("items", [])
            except Exception:
                return []

    async def ask(self, question: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {"question": question, "context": context or {}}
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/api/integration/ai/query",
                    json=payload,
                    headers=self._headers(),
                )
                if r.status_code == 404:
                    return {"answer": "AI Platform integration endpoint ещё не настроен в aitech.", "sources": []}
                r.raise_for_status()
                return r.json()
            except Exception as e:
                return {"answer": f"Ошибка AI: {e}", "sources": []}
