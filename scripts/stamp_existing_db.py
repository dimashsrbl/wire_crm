"""Validate a current pre-Alembic database and stamp the baseline revision."""
# ruff: noqa: E402

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from backend.config import ROOT_DIR
from backend.db import Base, engine
from backend.models import orm  # noqa: F401

POST_BASELINE_COLUMNS = {
    "request_types": {"schema_version"},
    "requests": {
        "form_schema_snapshot_json",
        "form_schema_version",
        "first_responded_at",
        "sla_started_at",
        "first_response_escalated",
        "sla_escalated_at",
        "sla_rule_id",
    },
    "sla_rules": {"escalation_pct", "created_at", "updated_at"},
}


def validate_existing_schema() -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    required_tables = set(Base.metadata.tables)
    if not existing_tables:
        raise RuntimeError("База пуста: используйте `alembic upgrade head`, а не stamp")

    missing_tables = sorted(required_tables - existing_tables)
    missing_columns: list[str] = []
    for table_name in sorted(required_tables & existing_tables):
        actual = {column["name"] for column in inspector.get_columns(table_name)}
        expected = set(Base.metadata.tables[table_name].columns.keys()) - POST_BASELINE_COLUMNS.get(table_name, set())
        missing_columns.extend(f"{table_name}.{name}" for name in sorted(expected - actual))

    if missing_tables or missing_columns:
        details = []
        if missing_tables:
            details.append("таблицы: " + ", ".join(missing_tables))
        if missing_columns:
            details.append("колонки: " + ", ".join(missing_columns))
        raise RuntimeError(
            "Схема не соответствует baseline; stamp небезопасен (" + "; ".join(details) + ")"
        )


def main() -> None:
    validate_existing_schema()
    config = Config(str(ROOT_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT_DIR / "alembic"))
    command.stamp(config, "0001_baseline")
    print("Существующая схема проверена и отмечена revision 0001_baseline")


if __name__ == "__main__":
    main()
