from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.wiretech_database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from backend.models import orm  # noqa: F401

    if not settings.wiretech_db_bootstrap:
        return
    Base.metadata.create_all(bind=engine)
    run_dev_bootstrap_migrations()


def run_dev_bootstrap_migrations() -> None:
    """Keep old development databases usable; production is Alembic-only."""
    if settings.is_production:
        raise RuntimeError("Ручные runtime-миграции запрещены в production")
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE requests ADD COLUMN IF NOT EXISTS assignment_scope VARCHAR(16) NOT NULL DEFAULT 'department'"
            )
        )
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS job_title VARCHAR(128)"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS bio TEXT"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_path VARCHAR(512)"))
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS parent_request_id UUID REFERENCES requests(id)"))
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS parent_stage_id UUID REFERENCES request_stages(id)"))
        conn.execute(
            text("ALTER TABLE request_stages ADD COLUMN IF NOT EXISTS delegated_request_id UUID REFERENCES requests(id)")
        )
        conn.execute(text("ALTER TABLE request_types ADD COLUMN IF NOT EXISTS schema_version INTEGER NOT NULL DEFAULT 1"))
        conn.execute(
            text(
                "ALTER TABLE requests ADD COLUMN IF NOT EXISTS "
                "form_schema_snapshot_json JSONB NOT NULL DEFAULT '{\"fields\":[]}'::jsonb"
            )
        )
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS form_schema_version INTEGER NOT NULL DEFAULT 1"))
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS first_responded_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS sla_started_at TIMESTAMPTZ"))
        conn.execute(
            text(
                "ALTER TABLE requests ADD COLUMN IF NOT EXISTS "
                "first_response_escalated BOOLEAN NOT NULL DEFAULT FALSE"
            )
        )
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS sla_escalated_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE requests ADD COLUMN IF NOT EXISTS sla_rule_id UUID REFERENCES sla_rules(id)"))
        conn.execute(text("ALTER TABLE sla_rules ADD COLUMN IF NOT EXISTS escalation_pct INTEGER NOT NULL DEFAULT 150"))
        conn.execute(text("ALTER TABLE sla_rules ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT now()"))
        conn.execute(text("ALTER TABLE sla_rules ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now()"))
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS personal_task_categories (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL REFERENCES users(id),
                    name VARCHAR(64) NOT NULL,
                    color VARCHAR(16) NOT NULL DEFAULT 'blue',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    UNIQUE (user_id, name)
                )
                """
            )
        )
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES personal_tasks(id) ON DELETE CASCADE"))
        conn.execute(
            text(
                "ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS "
                "category_id UUID REFERENCES personal_task_categories(id) ON DELETE SET NULL"
            )
        )
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS priority VARCHAR(16) NOT NULL DEFAULT 'normal'"))
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS reminder_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS reminder_sent_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS recurrence VARCHAR(16) NOT NULL DEFAULT 'none'"))
        conn.execute(
            text(
                """
                UPDATE personal_tasks
                SET color = CASE color
                    WHEN 'yellow' THEN 'amber'
                    WHEN 'red' THEN 'rose'
                    WHEN 'purple' THEN 'rose'
                    WHEN 'gray' THEN 'slate'
                    ELSE color
                END
                WHERE color IN ('yellow', 'red', 'purple', 'gray')
                """
            )
        )
