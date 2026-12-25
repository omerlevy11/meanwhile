from pathlib import Path
from typing import Any

import psycopg
import pytest

from meanwhile.db import migrate
from meanwhile.importer import import_people, import_snapshot
from tests.factories import person, record, write_jsonl


@pytest.fixture
def db(conn: psycopg.Connection, tmp_path: Path) -> psycopg.Connection:
    migrate(conn)
    import_snapshot(conn, write_jsonl(tmp_path / "events.jsonl", [record()]))
    return conn


def load(db: psycopg.Connection, tmp_path: Path, *people: dict[str, Any]) -> int:
    return import_people(db, write_jsonl(tmp_path / "people.jsonl", people))


def links(db: psycopg.Connection) -> list[Any]:
    return db.execute("SELECT event_id, person_id FROM event_people ORDER BY person_id").fetchall()


def test_people_are_linked_to_events(db: psycopg.Connection, tmp_path: Path) -> None:
    assert load(db, tmp_path, person()) == 1

    assert links(db) == [("Q179591", "Q36456")]


def test_events_missing_from_the_database_are_ignored(
    db: psycopg.Connection, tmp_path: Path
) -> None:
    load(db, tmp_path, person(events=["Q179591", "Q404"]))

    assert links(db) == [("Q179591", "Q36456")]


def test_importing_again_replaces_the_people(db: psycopg.Connection, tmp_path: Path) -> None:
    load(db, tmp_path, person())
    load(db, tmp_path, person(qid="Q1", name="Maharbal"))

    assert links(db) == [("Q179591", "Q1")]
    assert db.execute("SELECT name FROM people").fetchall() == [("Maharbal",)]


def test_a_malformed_line_is_reported(db: psycopg.Connection, tmp_path: Path) -> None:
    broken = person()
    del broken["name"]

    with pytest.raises(ValueError, match="line 2"):
        load(db, tmp_path, person(), broken)
