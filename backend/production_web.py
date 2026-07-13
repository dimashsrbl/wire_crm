from __future__ import annotations

import uvicorn

from backend.config import get_settings


def main() -> None:
    settings = get_settings()
    if not settings.is_production:
        raise RuntimeError("production_web требует WIRETECH_ENVIRONMENT=production")
    uvicorn.run(
        "backend.main:app",
        host=settings.wiretech_bind_host,
        port=settings.wiretech_crm_port,
        reload=False,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        access_log=False,
    )


if __name__ == "__main__":
    main()
