"""Create the complete V0 schema from the checked-in SQL semantic source."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema_path = Path(__file__).resolve().parents[2] / "migrations" / "001_initial.sql"
    connection = op.get_bind()
    # SQLAlchemy's execute API accepts one statement.  Accumulate complete
    # SQLite statements so trigger bodies containing semicolons remain intact;
    # executescript is intentionally avoided because it can alter transaction
    # boundaries behind Alembic's back.
    pending: list[str] = []
    for line in schema_path.read_text(encoding="utf-8").splitlines():
        pending.append(line)
        candidate = "\n".join(pending)
        if sqlite3.complete_statement(candidate):
            if candidate.strip():
                connection.exec_driver_sql(candidate)
            pending.clear()
    if "\n".join(pending).strip():
        raise RuntimeError("migrations/001_initial.sql ended with an incomplete statement")


def downgrade() -> None:
    connection = op.get_bind()
    tables = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT IN ('alembic_version', 'schema_migrations')"
    ).fetchall()
    populated = [name for (name,) in tables if connection.exec_driver_sql(f"SELECT 1 FROM \"{name.replace(chr(34), chr(34) * 2)}\" LIMIT 1").first()]
    if populated:
        raise RuntimeError(f"refusing to downgrade a populated schema: {', '.join(populated)}")
    objects = connection.exec_driver_sql(
        """SELECT type, name FROM sqlite_master
           WHERE name NOT LIKE 'sqlite_%' AND name NOT IN ('alembic_version', 'schema_migrations')
           ORDER BY CASE type WHEN 'trigger' THEN 0 WHEN 'view' THEN 1
                              WHEN 'index' THEN 2 WHEN 'table' THEN 3 ELSE 4 END,
                    name DESC"""
    ).fetchall()
    for object_type, name in objects:
        quoted = '"' + name.replace('"', '""') + '"'
        connection.exec_driver_sql(f"DROP {object_type.upper()} IF EXISTS {quoted}")
