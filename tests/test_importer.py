import json
from pathlib import Path
from typing import Any

import psycopg
import pytest

from meanwhile.db import migrate
from meanwhile.importer import import_snapshot, record_to_row, regions_for

JULIAN = "http://www.wikidata.org/entity/Q1985786"
GREGORIAN = "http://www.wikidata.org/entity/Q1985727"
SNAPSHOT = Path(__file__).resolve().parent.parent / "data" / "events.jsonl"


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


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


# --- record_to_row: pure mapping ---------------------------------------------------------


def test_bce_day_precision_record_maps_to_row() -> None:
    row = record_to_row(record())

    assert row is not None
    assert row["wikidata_id"] == "Q179591"
    assert (row["start_year"], row["start_month"], row["start_day"]) == (-215, 7, 29)
    assert row["start_precision"] == "day"
    assert row["calendar"] == "julian"
    assert (row["earliest_year"], row["latest_year"]) == (-215, -215)
    assert (row["lon"], row["lat"]) == (16.1325, 41.306388888)
    assert row["countries"] == ["Ancient Rome", "Italy"]
    assert row["regions"] == ["Europe"]
    assert row["sitelinks"] == 80


def test_year_precision_keeps_month_and_day_unknown() -> None:
    row = record_to_row(
        record(start={"time": "-0545-01-01T00:00:00Z", "precision": 9, "calendar": GREGORIAN})
    )

    assert row is not None
    assert (row["start_year"], row["start_month"], row["start_day"]) == (-545, None, None)
    assert row["start_precision"] == "year"


def test_century_precision_widens_the_search_window() -> None:
    row = record_to_row(
        record(start={"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": GREGORIAN})
    )

    assert row is not None
    assert (row["earliest_year"], row["latest_year"]) == (1801, 1900)


def test_end_date_extends_latest_year() -> None:
    row = record_to_row(
        record(
            start={"time": "1914-07-28T00:00:00Z", "precision": 11, "calendar": GREGORIAN},
            end={"time": "1918-11-11T00:00:00Z", "precision": 11, "calendar": GREGORIAN},
        )
    )

    assert row is not None
    assert (row["end_year"], row["end_month"], row["end_day"]) == (1918, 11, 11)
    assert row["end_precision"] == "day"
    assert (row["earliest_year"], row["latest_year"]) == (1914, 1918)


def test_end_before_start_skips_the_record() -> None:
    # The Satsuma Rebellion ran from 2005 to 1877 on Wikidata.
    row = record_to_row(
        record(
            start={"time": "1918-01-01T00:00:00Z", "precision": 9, "calendar": GREGORIAN},
            end={"time": "1914-01-01T00:00:00Z", "precision": 9, "calendar": GREGORIAN},
        )
    )

    assert row is None


def test_unsupported_start_precision_is_skipped() -> None:
    assert record_to_row(record(start={"time": "-10000-01-01T00:00:00Z", "precision": 3})) is None


def test_unsupported_end_precision_drops_only_the_end() -> None:
    row = record_to_row(
        record(end={"time": "-0100-01-01T00:00:00Z", "precision": 3, "calendar": GREGORIAN})
    )

    assert row is not None
    assert row["end_year"] is None


@pytest.mark.parametrize(
    "coordinates",
    [None, {"lon": 200.0, "lat": 10.0}, {"lon": 10.0, "lat": -91.0}],
)
def test_missing_or_impossible_coordinates_become_unknown(
    coordinates: dict[str, float] | None,
) -> None:
    row = record_to_row(record(coordinates=coordinates))

    assert row is not None
    assert (row["lon"], row["lat"]) == (None, None)


@pytest.mark.parametrize("label", ["", None, "Q179591"])
def test_missing_label_stays_unknown(label: str | None) -> None:
    # Wikidata's label service returns the QID itself when no English label exists.
    row = record_to_row(record(description="", label=label))

    assert row is not None
    assert row["description"] is None
    assert row["label"] is None


@pytest.mark.parametrize(
    ("continents", "expected"),
    [
        (["Europe"], ["Europe"]),
        (["Asia", "Europe"], ["Asia", "Europe"]),
        (["Insular Oceania"], ["Oceania"]),
        (["Australian continent", "Oceania"], ["Oceania"]),
        (["Central America"], ["North America"]),
        (["Eurasia"], []),
        (["Eurasia", "Asia"], ["Asia"]),
        ([], []),
    ],
)
def test_regions_normalise_wikidata_continents(continents: list[str], expected: list[str]) -> None:
    assert regions_for(continents) == expected


# --- import_snapshot: against real PostGIS -----------------------------------------------


def test_import_stores_events_with_location(conn: psycopg.Connection, tmp_path: Path) -> None:
    migrate(conn)
    path = write_jsonl(tmp_path / "events.jsonl", [record()])

    result = import_snapshot(conn, path)

    assert result.imported == 1
    row = conn.execute(
        """
        SELECT label, start_year, ST_X(location::geometry), ST_Y(location::geometry), regions
        FROM events WHERE wikidata_id = 'Q179591'
        """
    ).fetchone()
    assert row is not None
    assert row[0] == "Battle of Cannae"
    assert row[1] == -215
    assert row[2] == pytest.approx(16.1325)
    assert row[3] == pytest.approx(41.306388888)
    assert row[4] == ["Europe"]


def test_reimport_replaces_alternative_names(conn: psycopg.Connection, tmp_path: Path) -> None:
    migrate(conn)
    path = tmp_path / "events.jsonl"
    import_snapshot(conn, write_jsonl(path, [record(aliases=["Old name"])]))
    import_snapshot(conn, write_jsonl(path, [record(aliases=["Cannae, Battle of"])]))

    assert conn.execute("SELECT aliases FROM events").fetchone() == (["Cannae, Battle of"],)


def test_import_keeps_events_without_location(conn: psycopg.Connection, tmp_path: Path) -> None:
    migrate(conn)
    path = write_jsonl(
        tmp_path / "events.jsonl",
        [record(qid="Q195881", coordinates=None, countries=[], continents=[])],
    )

    import_snapshot(conn, path)

    row = conn.execute(
        "SELECT location, countries, regions FROM events WHERE wikidata_id = 'Q195881'"
    ).fetchone()
    assert row == (None, [], [])


def test_repeated_import_updates_instead_of_duplicating(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    migrate(conn)
    path = tmp_path / "events.jsonl"
    write_jsonl(path, [record(), record(qid="Q100", label="Other")])
    import_snapshot(conn, path)

    write_jsonl(path, [record(label="Battle of Cannae (216 BC)"), record(qid="Q100")])
    second = import_snapshot(conn, path)

    assert second.imported == 2
    count = conn.execute("SELECT count(*) FROM events").fetchone()
    assert count == (2,)
    label = conn.execute("SELECT label FROM events WHERE wikidata_id = 'Q179591'").fetchone()
    assert label == ("Battle of Cannae (216 BC)",)


def test_unlabelled_event_is_stored_with_unknown_label(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    migrate(conn)
    path = write_jsonl(tmp_path / "events.jsonl", [record(label="Q179591")])

    import_snapshot(conn, path)

    assert conn.execute("SELECT label FROM events").fetchone() == (None,)


def test_unknown_region_is_rejected_by_the_schema(conn: psycopg.Connection) -> None:
    migrate(conn)

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """
            INSERT INTO events (wikidata_id, event_type, start_year, start_precision,
                                earliest_year, latest_year, regions)
            VALUES ('Q1', 'battle', 1, 'year', 1, 1, ARRAY['Eurasia'])
            """
        )


def test_malformed_line_fails_with_its_line_number(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    migrate(conn)
    path = tmp_path / "events.jsonl"
    path.write_text(json.dumps(record()) + "\n" + '{"qid": "Q2"}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="line 2"):
        import_snapshot(conn, path)


def test_import_reports_skipped_records(conn: psycopg.Connection, tmp_path: Path) -> None:
    migrate(conn)
    path = write_jsonl(
        tmp_path / "events.jsonl",
        [record(), record(qid="Q2", start={"time": "-10000-01-01T00:00:00Z", "precision": 3})],
    )

    result = import_snapshot(conn, path)

    assert (result.imported, result.skipped) == (1, 1)


def test_full_snapshot_imports_and_reimports_cleanly(conn: psycopg.Connection) -> None:
    migrate(conn)
    lines = sum(1 for _ in SNAPSHOT.open(encoding="utf-8"))

    first = import_snapshot(conn, SNAPSHOT)
    second = import_snapshot(conn, SNAPSHOT)

    assert first.imported + first.skipped == lines
    assert 5_000 <= first.imported <= 20_000
    assert second == first
    count = conn.execute("SELECT count(*) FROM events").fetchone()
    assert count == (first.imported,)
