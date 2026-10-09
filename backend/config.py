from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


def _readable_env_file() -> str | None:
    path = ROOT_DIR / ".env"
    try:
        with path.open("r", encoding="utf-8"):
            pass
        return str(path)
    except OSError:
        return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_readable_env_file(), extra="ignore")

    wiretech_environment: Literal["development", "test", "production"] = "development"
    wiretech_app_version: str = "1.0.0"
    wiretech_bind_host: str = "127.0.0.1"
    wiretech_crm_port: int = 8001
    wiretech_database_url: str = "postgresql+psycopg://wiretech:wiretech@127.0.0.1:5433/wiretech_crm"
    wiretech_password_salt: str = "wiretech-local-salt-change-me"
    wiretech_session_hours: int = 168
    wiretech_admin_login: str = "admin"
    wiretech_admin_password: str = ""
    wiretech_auth_disabled: bool = False
    wiretech_db_bootstrap: bool = True
    wiretech_seed_enabled: bool = True
    wiretech_demo_seed_enabled: bool = True
    wiretech_scheduler_enabled: bool = True
    wiretech_embedded_scheduler_enabled: bool = True
    wiretech_scheduler_stale_minutes: int = 15
    wiretech_cookie_secure: bool = False
    wiretech_login_max_attempts: int = 5
    wiretech_login_window_seconds: int = 300
    wiretech_login_lockout_seconds: int = 900

    wiretech_attachments_dir: str = "data/attachments"
    wiretech_avatars_dir: str = "data/avatars"
    wiretech_max_attachment_mb: int = 50
    wiretech_request_attachment_quota_mb: int = 200
    wiretech_allowed_attachment_extensions: str = (
        "pdf,png,jpg,jpeg,gif,bmp,tif,tiff,webp,txt,csv,md,rtf,doc,docx,docm,xls,xlsx,xlsm,ppt,pptx,zip"
    )
    wiretech_antivirus_command: str = ""
    wiretech_antivirus_timeout_seconds: int = 30
    wiretech_max_avatar_mb: int = 5

    wiretech_log_dir: str = "logs"
    wiretech_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    wiretech_log_max_bytes: int = 10 * 1024 * 1024
    wiretech_log_backup_count: int = 10
    wiretech_scheduler_status_file: str = "data/scheduler-status.json"

    # Показ даты/времени (Word, Excel, «сегодня»). БД всегда UTC.
    wiretech_timezone: str = "Asia/Almaty"
    wiretech_work_hours_start: str = "09:00"
    wiretech_work_hours_end: str = "18:00"
    wiretech_sla_check_interval_min: int = 5

    wiretech_ai_url: str = "http://127.0.0.1:8000"
    wiretech_integration_secret: str = "change-me-shared-secret"
    wiretech_docs_dir: str = "../aitech/docs"

    # FaceID (микросервис на AI-машине в LAN). Проксируется через CRM-бэкенд.
    wiretech_face_enabled: bool = True
    wiretech_face_url: str = "http://192.168.10.133:8000"
    wiretech_face_secret: str = ""
    wiretech_face_timeout_seconds: int = 30
    wiretech_face_token_ttl_seconds: int = 120

    # Email (дублирование уведомлений). From можно менять без правки кода.
    wiretech_mail_enabled: bool = False
    wiretech_smtp_host: str = ""
    wiretech_smtp_port: int = 587
    wiretech_smtp_user: str = ""
    wiretech_smtp_password: str = ""
    wiretech_smtp_tls: bool = True
    wiretech_smtp_ssl: bool = False
    wiretech_smtp_timeout_seconds: int = 30
    wiretech_mail_from: str = ""
    wiretech_mail_reply_to: str = ""
    wiretech_public_base_url: str = ""
    # Типы уведомлений, которые НЕ дублируем на почту (через запятую)
    wiretech_mail_skip_types: str = "chat.message"

    @model_validator(mode="after")
    def validate_runtime_safety(self) -> "Settings":
        if self.wiretech_session_hours <= 0:
            raise ValueError("WIRETECH_SESSION_HOURS должен быть положительным")
        if min(
            self.wiretech_login_max_attempts,
            self.wiretech_login_window_seconds,
            self.wiretech_login_lockout_seconds,
            self.wiretech_max_attachment_mb,
            self.wiretech_request_attachment_quota_mb,
            self.wiretech_antivirus_timeout_seconds,
            self.wiretech_log_max_bytes,
            self.wiretech_log_backup_count,
            self.wiretech_scheduler_stale_minutes,
            self.wiretech_sla_check_interval_min,
        ) <= 0:
            raise ValueError("Числовые параметры безопасности должны быть положительными")
        if self.wiretech_scheduler_stale_minutes <= self.wiretech_sla_check_interval_min:
            raise ValueError("WIRETECH_SCHEDULER_STALE_MINUTES должен быть больше SLA interval")
        if self.wiretech_environment == "production":
            errors: list[str] = []
            if self.wiretech_auth_disabled:
                errors.append("WIRETECH_AUTH_DISABLED запрещён")
            if self.wiretech_db_bootstrap:
                errors.append("WIRETECH_DB_BOOTSTRAP должен быть выключен; используйте Alembic")
            if self.wiretech_demo_seed_enabled:
                errors.append("WIRETECH_DEMO_SEED_ENABLED должен быть выключен")
            if self.wiretech_embedded_scheduler_enabled:
                errors.append("WIRETECH_EMBEDDED_SCHEDULER_ENABLED должен быть выключен")
            if not self.wiretech_cookie_secure:
                errors.append("WIRETECH_COOKIE_SECURE должен быть включён")
            if self.wiretech_password_salt == "wiretech-local-salt-change-me":
                errors.append("WIRETECH_PASSWORD_SALT должен быть изменён")
            if self.wiretech_integration_secret == "change-me-shared-secret":
                errors.append("WIRETECH_INTEGRATION_SECRET должен быть изменён")
            if errors:
                raise ValueError("Небезопасная production-конфигурация: " + "; ".join(errors))
        return self

    @property
    def is_production(self) -> bool:
        return self.wiretech_environment == "production"

    @property
    def avatars_path(self) -> Path:
        p = Path(self.wiretech_avatars_dir)
        if not p.is_absolute():
            p = ROOT_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def attachments_path(self) -> Path:
        p = Path(self.wiretech_attachments_dir)
        if not p.is_absolute():
            p = ROOT_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolve_path(self, value: str, *, create: bool = False) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = ROOT_DIR / path
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def log_path(self) -> Path:
        return self.resolve_path(self.wiretech_log_dir, create=True)

    @property
    def scheduler_status_path(self) -> Path:
        path = self.resolve_path(self.wiretech_scheduler_status_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()
