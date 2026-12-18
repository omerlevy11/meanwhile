import psycopg
import pytest

from meanwhile.__main__ import main
from tests.conftest import TEST_DATABASE_URL


def test_migrate_command_applies_and_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS events, schema_migrations")
        conn.execute("DROP TYPE IF EXISTS date_precision, calendar_model")

    try:
        assert main(["migrate"]) == 0

        with psycopg.connect(TEST_DATABASE_URL) as conn:
            row = conn.execute("SELECT name FROM schema_migrations").fetchall()
        assert row == [("001_create_events.sql",)]
    finally:
        with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS events, schema_migrations")
            conn.execute("DROP TYPE IF EXISTS date_precision, calendar_model")


def test_unknown_command_fails() -> None:
    with pytest.raises(SystemExit):
        main(["explode"])
