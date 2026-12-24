import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.app import app, get_conn
from meanwhile.db import migrate
from meanwhile.importer import import_snapshot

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


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    migrate(conn)
    snapshot = tmp_path / "events.jsonl"
    records = [
        record(),
        record(
            qid="Q195881",
            label="Q195881",
            description=None,
            start={"time": "-0545-01-01T00:00:00Z", "precision": 9, "calendar": JULIAN},
            coordinates=None,
            countries=[],
            continents=[],
            wikipedia_url=None,
        ),
        record(
            qid="Q2",
            label="Augustan era",
            start={"time": "-0029-01-01T00:00:00Z", "precision": 9, "calendar": JULIAN},
            end={"time": "0014-08-19T00:00:00Z", "precision": 11, "calendar": JULIAN},
        ),
        record(
            qid="Q3",
            label="Long drought",
            start={"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": None},
            end={"time": "1950-01-01T00:00:00Z", "precision": 7, "calendar": None},
        ),
        record(
            qid="Q361",
            label="World War I",
            start={"time": "1914-07-28T00:00:00Z", "precision": 11, "calendar": None},
            end={"time": "1918-11-11T00:00:00Z", "precision": 11, "calendar": None},
        ),
    ]
    snapshot.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    import_snapshot(conn, snapshot)

    def test_conn() -> Iterator[psycopg.Connection]:
        yield conn

    app.dependency_overrides[get_conn] = test_conn
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_get_event_returns_dates_place_and_source(client: TestClient) -> None:
    response = client.get("/events/Q179591")

    assert response.status_code == 200
    assert response.json() == {
        "id": "Q179591",
        "label": "Battle of Cannae",
        "description": "battle of the Second Punic War",
        "event_type": "battle",
        "date": {
            "display": "29 July 216 BCE",
            "start": {"year": -215, "month": 7, "day": 29, "precision": "day"},
            "end": None,
            "calendar": "julian",
            "earliest_year": -215,
            "latest_year": -215,
        },
        "location": {"lat": 41.306388888, "lon": 16.1325},
        "countries": ["Ancient Rome", "Italy"],
        "regions": ["Europe"],
        "source": {
            "wikidata_url": "https://www.wikidata.org/wiki/Q179591",
            "wikipedia_url": "https://en.wikipedia.org/wiki/Battle_of_Cannae",
        },
    }


def test_unknown_values_are_returned_as_null(client: TestClient) -> None:
    body = client.get("/events/Q195881").json()

    assert body["label"] is None
    assert body["description"] is None
    assert body["location"] is None
    assert body["countries"] == []
    assert body["date"]["display"] == "546 BCE"
    assert body["date"]["start"] == {"year": -545, "month": None, "day": None, "precision": "year"}
    assert body["source"]["wikipedia_url"] is None
    assert body["source"]["wikidata_url"] == "https://www.wikidata.org/wiki/Q195881"


def test_date_range_shows_start_and_end(client: TestClient) -> None:
    date = client.get("/events/Q361").json()["date"]

    assert date["display"] == "28 July 1914 – 11 November 1918"
    assert date["end"] == {"year": 1918, "month": 11, "day": 11, "precision": "day"}
    assert (date["earliest_year"], date["latest_year"]) == (1914, 1918)
    assert date["calendar"] == "unknown"


def test_range_across_the_era_boundary_labels_both_ends(client: TestClient) -> None:
    date = client.get("/events/Q2").json()["date"]

    assert date["display"] == "30 BCE – 19 August 14 CE"
    assert (date["earliest_year"], date["latest_year"]) == (-29, 14)


def test_coarse_range_uses_period_labels(client: TestClient) -> None:
    date = client.get("/events/Q3").json()["date"]

    assert date["display"] == "19th century – 20th century"
    assert (date["earliest_year"], date["latest_year"]) == (1801, 2000)


def test_missing_event_is_404(client: TestClient) -> None:
    response = client.get("/events/Q1")

    assert response.status_code == 404
    assert response.json() == {"detail": "event not found"}


@pytest.mark.parametrize("bad_id", ["179591", "P585", "Q0", "Q12x", "q179591"])
def test_malformed_id_is_rejected(client: TestClient, bad_id: str) -> None:
    assert client.get(f"/events/{bad_id}").status_code == 422
