from typing import Any

import psycopg
import pytest

from meanwhile.db import migrate


def insert_event(conn: psycopg.Connection, **overrides: Any) -> None:
    row: dict[str, Any] = {
        "wikidata_id": "Q179591",
        "label": "Battle of Cannae",
        "event_type": "battle",
        "start_year": -215,
        "start_month": 7,
        "start_day": 29,
        "start_precision": "day",
        "calendar": "gregorian",
        "earliest_year": -215,
        "latest_year": -215,
    }
    row.update(overrides)
    columns = ", ".join(row)
    placeholders = ", ".join(f"%({name})s" for name in row)
    conn.execute(f"INSERT INTO events ({columns}) VALUES ({placeholders})", row)


def test_migrate_creates_events_table(conn: psycopg.Connection) -> None:
    migrate(conn)

    row = conn.execute("SELECT to_regclass('public.events') IS NOT NULL").fetchone()
    assert row == (True,)


def test_migrate_twice_is_a_no_op(conn: psycopg.Connection) -> None:
    first = migrate(conn)
    second = migrate(conn)

    assert first == [
        "001_create_events.sql",
        "002_event_places_and_notability.sql",
        "003_search_indexes.sql",
        "004_map_index.sql",
        "005_search_text.sql",
        "006_typo_distance.sql",
        "007_event_aliases.sql",
        "008_people.sql",
        "009_event_connections.sql",
        "010_connection_quotes.sql",
    ]
    assert second == []


def test_bce_event_with_location_is_stored(conn: psycopg.Connection) -> None:
    migrate(conn)
    insert_event(conn)
    conn.execute(
        "UPDATE events SET location = ST_MakePoint(%s, %s)::geography WHERE wikidata_id = %s",
        (16.1325, 41.306388888, "Q179591"),
    )

    row = conn.execute(
        "SELECT start_year, ST_Y(location::geometry) FROM events WHERE wikidata_id = 'Q179591'"
    ).fetchone()
    assert row is not None
    assert row[0] == -215
    assert row[1] == pytest.approx(41.306388888)


def test_event_without_location_or_month_is_allowed(conn: psycopg.Connection) -> None:
    migrate(conn)

    insert_event(
        conn,
        wikidata_id="Q195881",
        start_year=-545,
        start_month=None,
        start_day=None,
        start_precision="year",
        earliest_year=-545,
        latest_year=-545,
    )

    row = conn.execute(
        "SELECT location, start_month, start_day FROM events WHERE wikidata_id = 'Q195881'"
    ).fetchone()
    assert row == (None, None, None)


def test_duplicate_wikidata_id_is_rejected(conn: psycopg.Connection) -> None:
    migrate(conn)
    insert_event(conn)

    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_event(conn)


@pytest.mark.parametrize(
    "overrides",
    [
        {"wikidata_id": "P585"},
        {"start_month": 13},
        {"start_day": 32},
        {"start_month": None, "start_day": 29},
        {"start_precision": "hour"},
        {"earliest_year": -200, "latest_year": -215},
        {"end_year": -214, "end_precision": None},
    ],
)
def test_invalid_rows_are_rejected(conn: psycopg.Connection, overrides: dict[str, Any]) -> None:
    migrate(conn)

    with pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.InvalidTextRepresentation)):
        insert_event(conn, **overrides)


def test_search_indexes_exist(conn: psycopg.Connection) -> None:
    migrate(conn)
    rows = conn.execute(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'events' AND indexname LIKE %s",
        ("events_%_search_idx",),
    ).fetchall()

    assert sorted(name for (name,) in rows) == [
        "events_countries_search_idx",
        "events_names_search_idx",
        "events_period_search_idx",
        "events_rank_search_idx",
    ]
