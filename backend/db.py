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
        conn.execute(text("ALTER TABLE personal_tasks ADD COLUMN IF NOT EXISTS visibility VARCHAR(16) NOT NULL DEFAULT 'private'"))
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS personal_task_shares (
                    id UUID PRIMARY KEY,
                    task_id UUID NOT NULL REFERENCES personal_tasks(id) ON DELETE CASCADE,
                    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    UNIQUE (task_id, user_id)
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_personal_task_shares_user ON personal_task_shares (user_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_personal_task_shares_task ON personal_task_shares (task_id)"))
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
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS staff_positions (
                    id UUID PRIMARY KEY,
                    department_id UUID NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
                    title VARCHAR(128) NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT now(),
                    UNIQUE (department_id, title)
                )
                """
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS idx_staff_positions_department ON staff_positions (department_id)")
        )
        conn.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS position_id UUID REFERENCES staff_positions(id) ON DELETE SET NULL")
        )
        conn.execute(text("ALTER TABLE chat_members ADD COLUMN IF NOT EXISTS last_read_at TIMESTAMPTZ"))
        # One-shot backfill only for legacy rows that never had a read cursor
        conn.execute(
            text(
                """
                UPDATE chat_members
                SET last_read_at = COALESCE(joined_at, NOW())
                WHERE last_read_at IS NULL
                  AND joined_at < NOW() - INTERVAL '1 minute'
                """
            )
        )
        conn.execute(text("ALTER TABLE approval_tasks ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ"))
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS review_decision VARCHAR(16)")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS review_comment TEXT")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS product_url VARCHAR(1024)")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisitions ADD COLUMN IF NOT EXISTS urgency_days INTEGER")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS procurement_comment TEXT")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS logistics_status VARCHAR(32)")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS logistics_due_date DATE")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS logistics_eta_days INTEGER")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisitions ADD COLUMN IF NOT EXISTS urgency_reminder_sent_at TIMESTAMPTZ")
        )
        conn.execute(
            text(
                "ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS logistics_reminder_sent_at TIMESTAMPTZ"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS logistics_assignee_id UUID"
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS project_comment_attachments (
                    id UUID PRIMARY KEY,
                    comment_id UUID NOT NULL REFERENCES project_comments(id) ON DELETE CASCADE,
                    uploaded_by_id UUID NOT NULL REFERENCES users(id),
                    path VARCHAR(512) NOT NULL,
                    name VARCHAR(256) NOT NULL,
                    size INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT now()
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_project_comment_attachments_comment "
                "ON project_comment_attachments (comment_id, created_at)"
            )
        )
        conn.execute(
            text("ALTER TABLE purchase_requisitions ADD COLUMN IF NOT EXISTS request_no VARCHAR(64)")
        )
        conn.execute(
            text("ALTER TABLE purchase_requisition_lines ADD COLUMN IF NOT EXISTS kp_status VARCHAR(16)")
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS pr_kp_offers (
                    id UUID PRIMARY KEY,
                    requisition_id UUID NOT NULL REFERENCES purchase_requisitions(id) ON DELETE CASCADE,
                    created_by_id UUID NOT NULL REFERENCES users(id),
                    kp_url VARCHAR(1024),
                    comment TEXT,
                    status VARCHAR(16) NOT NULL DEFAULT 'sent',
                    decided_by_id UUID REFERENCES users(id),
                    decided_at TIMESTAMPTZ,
                    decision_comment TEXT,
                    created_at TIMESTAMPTZ DEFAULT now()
                )
                """
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS idx_pr_kp_offers_pr ON pr_kp_offers (requisition_id, created_at)")
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS pr_kp_offer_lines (
                    id UUID PRIMARY KEY,
                    offer_id UUID NOT NULL REFERENCES pr_kp_offers(id) ON DELETE CASCADE,
                    line_id UUID NOT NULL REFERENCES purchase_requisition_lines(id) ON DELETE CASCADE,
                    UNIQUE (offer_id, line_id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS pr_kp_offer_attachments (
                    id UUID PRIMARY KEY,
                    offer_id UUID NOT NULL REFERENCES pr_kp_offers(id) ON DELETE CASCADE,
                    path VARCHAR(512) NOT NULL,
                    name VARCHAR(256) NOT NULL,
                    size INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT now()
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_pr_kp_offer_attachments_offer "
                "ON pr_kp_offer_attachments (offer_id, created_at)"
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS pr_payment_attachments (
                    id UUID PRIMARY KEY,
                    payment_id UUID NOT NULL REFERENCES pr_payments(id) ON DELETE CASCADE,
                    kind VARCHAR(32) NOT NULL,
                    path VARCHAR(512) NOT NULL,
                    name VARCHAR(256) NOT NULL,
                    size INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ DEFAULT now()
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_pr_payment_attachments_payment "
                "ON pr_payment_attachments (payment_id, kind, created_at)"
            )
        )
        conn.execute(text("ALTER TABLE chat_channels ADD COLUMN IF NOT EXISTS entity_type VARCHAR(32)"))
        conn.execute(text("ALTER TABLE chat_channels ADD COLUMN IF NOT EXISTS entity_id UUID"))
        conn.execute(text("ALTER TABLE chat_channels ADD COLUMN IF NOT EXISTS is_archived BOOLEAN NOT NULL DEFAULT false"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_chat_channels_entity "
                "ON chat_channels (entity_type, entity_id)"
            )
        )
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS email VARCHAR(256)"))
        conn.execute(
            text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_notifications BOOLEAN NOT NULL DEFAULT TRUE"
            )
        )
        conn.execute(
            text(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower
                ON users (lower(email))
                WHERE email IS NOT NULL AND btrim(email) <> ''
                """
            )
        )
     