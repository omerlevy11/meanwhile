"""Database helpers: a minimal, ordered SQL migration runner."""

from importlib.resources import files

import psycopg

_MIGRATIONS = files("meanwhile") / "migrations"


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply pending migrations in name order and return the names applied.

    Runs inside the caller's transaction; the caller commits.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name       text PRIMARY KEY,
            applied_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
    pending = sorted(
        entry.name
        for entry in _MIGRATIONS.iterdir()
        if entry.name.endswith(".sql") and entry.name not in applied
    )
    for name in pending:
        conn.execute((_MIGRATIONS / name).read_text(encoding="utf-8"))
        conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (name,))
    return pending
