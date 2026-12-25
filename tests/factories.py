"""Builders for snapshot records and an API client over a rolled-back connection."""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from fastapi.testclient import TestClient

from meanwhile.app import app, get_conn
from meanwhile.db import migrate
from meanwhile.importer import import_people, import_snapshot

JULIAN = "http://www.wikidata.org/entity/Q1985786"


def record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "qid": "Q179591",
        "label": "Battle of Cannae",
        "description": "battle of the Second Punic War",
        "event_type": "battle",
        "sitelinks": 80,
        "start": {"time": "-0215-07-29T00:00:00Z", "precision": 11, "calendar": JULIAN},
        "end": None,
        "coordinates": {"lon": 16.1325, "lat": 41.306388888},
        "countries": ["Ancient Rome", "Italy"],
        "continents": ["Europe"],
        "wikipedia_url": "https://en.wikipedia.org/wiki/Battle_of_Cannae",
    }
    base.update(overrides)
    return base


def person(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "qid": "Q36456",
        "name": "Hannibal",
        "aliases": ["Hannibal Barca"],
        "sitelinks": 150,
        "events": ["Q179591"],
    }
    base.update(overrides)
    return base


def write_jsonl(path: Path, records: Sequence[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


@contextmanager
def api_client(
    conn: psycopg.Connection,
    tmp_path: Path,
    records: list[dict[str, Any]],
    people: Sequence[dict[str, Any]] = (),
) -> Iterator[TestClient]:
    migrate(conn)
    import_snapshot(conn, write_jsonl(tmp_path / "events.jsonl", records))
    import_people(conn, write_jsonl(tmp_path / "people.jsonl", people))

    def test_conn() -> Iterator[psycopg.Connection]:
        yield conn

    app.dependency_overrides[get_conn] = test_conn
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
