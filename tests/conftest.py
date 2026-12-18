import os
from collections.abc import Iterator

import psycopg
import pytest

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://meanwhile:meanwhile@localhost:5432/meanwhile_test"
)


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    """A connection whose work is rolled back after each test.

    Postgres DDL is transactional, so even migrations leave no trace.
    """
    with psycopg.connect(TEST_DATABASE_URL) as connection:
        yield connection
        connection.rollback()
