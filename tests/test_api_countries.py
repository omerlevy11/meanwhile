from pathlib import Path

import psycopg

from tests.factories import api_client, record


def test_countries_lists_each_name_once_with_the_most_events_first(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", countries=["Italy"]),
        record(qid="Q2", countries=["Peru", "Chile"]),
        record(qid="Q3", countries=["Peru"]),
        record(qid="Q4", countries=[]),
    ]
    with api_client(conn, tmp_path, records) as client:
        response = client.get("/countries")

    assert response.status_code == 200
    assert response.json() == [
        {"name": "Peru", "events": 2},
        {"name": "Chile", "events": 1},
        {"name": "Italy", "events": 1},
    ]
