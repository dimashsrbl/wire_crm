"""Baseline the existing WireTech PostgreSQL schema.

Empty databases are created by ``alembic upgrade head``. Existing databases
must be validated and stamped with ``python scripts/stamp_existing_db.py``.
"""

from alembic import op
from sqlalchemy import inspect

from backend.db import Base
from backend.models import orm  # noqa: F401

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(inspect(bind).get_table_names())
    application_tables = set(Base.metadata.tables)
    if existing & application_tables:
        raise RuntimeError(
            "Обнаружена существующая схема. Не запускайте baseline поверх неё: "
            "сначала выполните python scripts/stamp_existing_db.py"
        )
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    raise RuntimeError("Downgrade baseline отключён, чтобы исключить случайное удаление существующей схемы")
