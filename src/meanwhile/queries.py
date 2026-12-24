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


# For each region, the most notable events whose
# possible years overlap the period and that share no region with the event
# itself (so a battle in Russia, tagged Europe and Asia, is not "elsewhere" from
# Waterloo). An event listed under several other regions can
# appear in each of them; events with no known region are left out, since we
# can't say where they happened.
_MEANWHILE = f"""
WITH ranked AS (
    SELECT r.region AS meanwhile_region,
           row_number() OVER (
               PARTITION BY r.region ORDER BY e.sitelinks DESC, e.wikidata_id
           ) AS rank,
           {EVENT_COLUMNS}
    FROM events AS e
    CROSS JOIN LATERAL unnest(e.regions) AS r(region)
    WHERE e.earliest_year <= %(to_year)s
      AND e.latest_year >= %(from_year)s
      AND e.wikidata_id <> %(wikidata_id)s
      AND NOT e.regions && %(exclude_regions)s::text[]
)
SELECT * FROM ranked
WHERE rank <= %(per_region)s
ORDER BY meanwhile_region, rank
"""


def meanwhile(
    conn: psycopg.Connection,
    *,
    wikidata_id: str,
    from_year: int,
    to_year: int,
    exclude_regions: list[str],
    per_region: int,
) -> list[dict[str, Any]]:
    """Rows ordered by region, then rank, each with its group in `meanwhile_region`."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            _MEANWHILE,
            {
                "wikidata_id": wikidata_id,
                "from_year": from_year,
                "to_year": to_year,
                "exclude_regions": exclude_regions,
                "per_region": per_region,
            },
        )
        return cursor.fetchall()
