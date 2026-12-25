"""Load the JSONL snapshots into the events, people and event_people tables.

The import is repeatable: events are upserted on wikidata_id and people are replaced,
inside one transaction, so running it twice never creates duplicates.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from meanwhile.dates import HistoricalDate, parse_wikidata_time

# Wikidata's continent labels, mapped to the regions "Meanwhile" spreads results across.
# Composite labels (Eurasia, Afro-Eurasia, Americas) are dropped: they don't say which region.
REGIONS = ("Africa", "Antarctica", "Asia", "Europe", "North America", "Oceania", "South America")
_REGION_ALIASES = {
    "Insular Oceania": "Oceania",
    "Australian continent": "Oceania",
    "Central America": "North America",
}

_UPSERT = """
INSERT INTO events (
    wikidata_id, label, aliases, description, event_type,
    start_year, start_month, start_day, start_precision,
    end_year, end_month, end_day, end_precision, calendar,
    earliest_year, latest_year,
    location, countries, regions, sitelinks, wikipedia_url
) VALUES (
    %(wikidata_id)s, %(label)s, %(aliases)s, %(description)s, %(event_type)s,
    %(start_year)s, %(start_month)s, %(start_day)s, %(start_precision)s,
    %(end_year)s, %(end_month)s, %(end_day)s, %(end_precision)s, %(calendar)s,
    %(earliest_year)s, %(latest_year)s,
    CASE WHEN %(lon)s::float8 IS NULL THEN NULL
         ELSE ST_SetSRID(ST_MakePoint(%(lon)s::float8, %(lat)s::float8), 4326)::geography END,
    %(countries)s, %(regions)s, %(sitelinks)s, %(wikipedia_url)s
)
ON CONFLICT (wikidata_id) DO UPDATE SET
    label = EXCLUDED.label,
    aliases = EXCLUDED.aliases,
    description = EXCLUDED.description,
    event_type = EXCLUDED.event_type,
    start_year = EXCLUDED.start_year,
    start_month = EXCLUDED.start_month,
    start_day = EXCLUDED.start_day,
    start_precision = EXCLUDED.start_precision,
    end_year = EXCLUDED.end_year,
    end_month = EXCLUDED.end_month,
    end_day = EXCLUDED.end_day,
    end_precision = EXCLUDED.end_precision,
    calendar = EXCLUDED.calendar,
    earliest_year = EXCLUDED.earliest_year,
    latest_year = EXCLUDED.latest_year,
    location = EXCLUDED.location,
    countries = EXCLUDED.countries,
    regions = EXCLUDED.regions,
    sitelinks = EXCLUDED.sitelinks,
    wikipedia_url = EXCLUDED.wikipedia_url,
    imported_at = now()
"""


@dataclass(frozen=True)
class ImportResult:
    imported: int
    skipped: int


def regions_for(continents: list[str]) -> list[str]:
    """Normalise Wikidata continent labels to a sorted list of known regions."""
    mapped = {_REGION_ALIASES.get(name, name) for name in continents}
    return sorted(mapped & set(REGIONS))


def _parse(time_value: dict[str, Any] | None) -> HistoricalDate | None:
    if time_value is None:
        return None
    try:
        return parse_wikidata_time(
            time_value["time"], time_value["precision"], time_value.get("calendar")
        )
    except ValueError:
        return None


def _coordinates(record: dict[str, Any]) -> tuple[float | None, float | None]:
    point = record.get("coordinates")
    if not point:
        return (None, None)
    lon, lat = float(point["lon"]), float(point["lat"])
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return (None, None)
    return (lon, lat)


def _label(record: dict[str, Any]) -> str | None:
    """The English label, or None. Wikidata returns the QID itself when there is none."""
    label = record.get("label")
    if not label or label == record["qid"]:
        return None
    return str(label)


def record_to_row(record: dict[str, Any]) -> dict[str, Any] | None:
    """Turn one snapshot record into query parameters, or None if it can't be dated."""
    start = _parse(record["start"])
    if start is None:
        return None
    end = _parse(record.get("end"))
    if end is not None and end.year_range()[1] < start.year_range()[0]:
        return None  # One of the two is wrong, and we can't tell which.

    earliest, latest = start.year_range()
    if end is not None:
        latest = max(latest, end.year_range()[1])
    lon, lat = _coordinates(record)

    return {
        "wikidata_id": record["qid"],
        "label": _label(record),
        "aliases": record.get("aliases") or [],
        "description": record.get("description") or None,
        "event_type": record["event_type"],
        "start_year": start.year,
        "start_month": start.month,
        "start_day": start.day,
        "start_precision": start.precision.name.lower(),
        "end_year": end.year if end else None,
        "end_month": end.month if end else None,
        "end_day": end.day if end else None,
        "end_precision": end.precision.name.lower() if end else None,
        "calendar": start.calendar.value,
        "earliest_year": earliest,
        "latest_year": latest,
        "lon": lon,
        "lat": lat,
        "countries": sorted(record.get("countries") or []),
        "regions": regions_for(record.get("continents") or []),
        "sitelinks": int(record.get("sitelinks") or 0),
        "wikipedia_url": record.get("wikipedia_url") or None,
    }


def import_snapshot(conn: psycopg.Connection, path: Path) -> ImportResult:
    """Upsert every datable record of a JSONL snapshot. Runs in the caller's transaction."""
    rows, skipped = [], 0
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = record_to_row(json.loads(line))
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{path}: line {number}: malformed record: {error!r}") from error
            if row is None:
                skipped += 1
            else:
                rows.append(row)
    with conn.cursor() as cursor:
        cursor.executemany(_UPSERT, rows)
    return ImportResult(imported=len(rows), skipped=skipped)


def import_people(conn: psycopg.Connection, path: Path) -> int:
    """Replace all people with a JSONL snapshot's. Runs in the caller's transaction.

    Import the events first: a person's events that aren't in the database are ignored.
    """
    people, links = [], []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                other_names = "\n".join(record["aliases"])
                people.append((record["qid"], record["name"], other_names, record["sitelinks"]))
                links += [(record["qid"], event_id) for event_id in record["events"]]
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{path}: line {number}: malformed record: {error!r}") from error
    with conn.cursor() as cursor:
        cursor.execute("DELETE FROM people")  # takes their event_people rows with them
        cursor.executemany(
            "INSERT INTO people (wikidata_id, name, other_names, sitelinks)"
            " VALUES (%s, %s, %s, %s)",
            people,
        )
        cursor.executemany(
            "INSERT INTO event_people (person_id, event_id)"
            " SELECT %s, wikidata_id FROM events WHERE wikidata_id = %s",
            links,
        )
    return len(people)


def import_connections(conn: psycopg.Connection, path: Path) -> int:
    """Replace all connections with a JSONL file's. Runs in the caller's transaction.

    Import the events first: a connection to an event that isn't in the database is left out.
    """
    connections = []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                connections.append((record["kind"], record["from"], record["to"]))
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{path}: line {number}: malformed record: {error!r}") from error
    with conn.cursor() as cursor:
        cursor.execute("DELETE FROM event_connections")
        cursor.executemany(
            "INSERT INTO event_connections (kind, from_event, to_event)"
            " SELECT %s, a.wikidata_id, b.wikidata_id FROM events AS a, events AS b"
            " WHERE a.wikidata_id = %s AND b.wikidata_id = %s",
            connections,
        )
        return max(cursor.rowcount, 0)


def import_causes(conn: psycopg.Connection, path: Path) -> int:
    """Add the causes that Wikipedia states, each with its sentence, to the connections.

    Runs in the caller's transaction. Import the connections first: that clears old causes.
    """
    causes = []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                causes.append({key: record[key] for key in ("cause", "effect", "quote", "article")})
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{path}: line {number}: malformed record: {error!r}") from error
    with conn.cursor() as cursor:
        # A cause says more than "came before".
        cursor.executemany(
            "DELETE FROM event_connections"
            " WHERE kind = 'precedes' AND from_event = %(cause)s AND to_event = %(effect)s",
            causes,
        )
        cursor.executemany(
            "INSERT INTO event_connections (kind, from_event, to_event, quote, quote_article)"
            " SELECT 'cause', a.wikidata_id, b.wikidata_id, %(quote)s, %(article)s"
            " FROM events AS a, events AS b"
            " WHERE a.wikidata_id = %(cause)s AND b.wikidata_id = %(effect)s"
            " ON CONFLICT (from_event, kind, to_event) DO UPDATE"
            " SET quote = EXCLUDED.quote, quote_article = EXCLUDED.quote_article",
            causes,
        )
        return max(cursor.rowcount, 0)
