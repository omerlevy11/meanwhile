"""Hand-written, parameterized SQL for the API."""

from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

EVENT_COLUMNS = """
    wikidata_id, label, description, event_type,
    start_year, start_month, start_day, start_precision::text AS start_precision,
    end_year, end_month, end_day, end_precision::text AS end_precision,
    calendar::text AS calendar, earliest_year, latest_year,
    ST_Y(location::geometry) AS lat, ST_X(location::geometry) AS lon,
    countries, regions, wikipedia_url
"""

# Served by the unique index behind events.wikidata_id (migration 001).
_GET_EVENT = f"SELECT {EVENT_COLUMNS} FROM events WHERE wikidata_id = %(wikidata_id)s"


def get_event(conn: psycopg.Connection, wikidata_id: str) -> dict[str, Any] | None:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_GET_EVENT, {"wikidata_id": wikidata_id})
        return cursor.fetchone()


def _like_pattern(text: str) -> str:
    """Match `text` as a literal substring: escape ILIKE's wildcards and its escape char."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_events(
    conn: psycopg.Connection,
    *,
    text: str | None,
    from_year: int | None,
    to_year: int | None,
    region: str | None,
    country: str | None,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    """Events matching every given filter, most notable (most sitelinks) first.

    A period matches every event whose possible years overlap it, so imprecise
    dates ("19th century") are found by any year they could be.
    Only the filters that were given go into the SQL, so each query gets a plan
    for the conditions it actually has.
    """
    conditions: list[sql.Composable] = []
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if text is not None:
        conditions.append(sql.SQL("label ILIKE %(pattern)s"))
        params["pattern"] = _like_pattern(text)
    if from_year is not None:
        conditions.append(sql.SQL("latest_year >= %(from_year)s"))
        params["from_year"] = from_year
    if to_year is not None:
        conditions.append(sql.SQL("earliest_year <= %(to_year)s"))
        params["to_year"] = to_year
    if region is not None:
        conditions.append(sql.SQL("regions @> ARRAY[%(region)s]::text[]"))
        params["region"] = region
    if country is not None:
        conditions.append(sql.SQL("countries @> ARRAY[%(country)s]::text[]"))
        params["country"] = country
    where = sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("TRUE")
    query = sql.SQL(
        "SELECT " + EVENT_COLUMNS + " FROM events WHERE {where}"
        " ORDER BY sitelinks DESC, wikidata_id"
        " LIMIT %(limit)s OFFSET %(offset)s"
    ).format(where=where)
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()
