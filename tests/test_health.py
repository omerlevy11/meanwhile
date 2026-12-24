import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.app import app
from tests.conftest import TEST_DATABASE_URL


def test_health_returns_ok() -> None:
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_startup_without_database_url_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"), TestClient(app):
        pass


def test_startup_opens_a_working_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)

    with TestClient(app), app.state.pool.connection() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_request_works_after_the_database_closed_idle_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serverless Postgres suspends when idle, which closes the pool's connections."""
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)

    with TestClient(app), psycopg.connect(TEST_DATABASE_URL, autocommit=True) as admin:
        with app.state.pool.connection() as conn:
            idle_pid = conn.info.backend_pid
        admin.execute("SELECT pg_terminate_backend(%s, 5000)", (idle_pid,))

        with app.state.pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone() == (1,)
