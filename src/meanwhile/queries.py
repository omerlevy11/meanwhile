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


# What a search looks through. The trigram index of migration 007 is on this expression.
_SEARCHED_TEXT = "search_names(label, aliases)"

# A word is escaped after search_text() has normalized it, because normalizing can produce
# a pattern character (fullwidth "％" becomes "%"). _ESCAPED_LIKE takes LIKE's wildcards
# literally; in _ESCAPED_REGEX every character that isn't a letter or digit is literal.
_ESCAPED_LIKE = r"regexp_replace(search_text({word}), '([\\%%_])', '\\\1', 'g')"
_SHORT_WORD = 3  # letters; a word this short starts too many others to say much
_ESCAPED_REGEX = r"regexp_replace(search_text({word}), '([^[:alnum:]])', '\\\1', 'g')"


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

    Text matches events whose names (the label and the alternative names) contain each of
    its words, in any order. Events where every word matches the start of a word come
    first, so "acre" finds Acre before a massacre. Before those come events with the short
    words as whole words, so "wwi" finds World War I before WWII.
    A period matches every event whose possible years overlap it, so imprecise
    dates ("19th century") are found by any year they could be.
    Only the filters that were given go into the SQL, so each query gets a plan
    for the conditions it actually has.
    """
    conditions: list[sql.Composable] = []
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    word_starts: list[sql.Composable] = []
    short_words: list[sql.Composable] = []
    for i, word in enumerate((text or "").split()):
        placeholder = sql.Placeholder(f"word{i}")
        conditions.append(
            sql.SQL(_SEARCHED_TEXT + " LIKE '%%' || " + _ESCAPED_LIKE + " || '%%'").format(
                word=placeholder
            )
        )
        word_starts.append(
            sql.SQL(_SEARCHED_TEXT + r" ~ ('\m' || " + _ESCAPED_REGEX + ")").format(
                word=placeholder
            )
        )
        if len(word) <= _SHORT_WORD:
            short_words.append(
                sql.SQL(_SEARCHED_TEXT + r" ~ ('\m' || " + _ESCAPED_REGEX + r" || '\M')").format(
                    word=placeholder
                )
            )
        params[f"word{i}"] = word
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
    rank = sql.SQL("").join(
        sql.SQL("({}) DESC, ").format(sql.SQL(" AND ").join(matches))
        for matches in (short_words, word_starts)
        if matches
    )
    query = sql.SQL(
        "SELECT " + EVENT_COLUMNS + " FROM events WHERE {where}"
        " ORDER BY {rank}sitelinks DESC, wikidata_id"
        " LIMIT %(limit)s OFFSET %(offset)s"
    ).format(where=where, rank=rank)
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


# Points inside one or two boxes (two when the area crosses the antimeridian) whose
# possible years overlap the range, most notable first. Boxes are compared in plain
# longitude/latitude (geometry), so their edges follow the map's straight lines;
# migration 004 indexes location::geometry for this.
_MAP_EVENTS = f"""
SELECT {EVENT_COLUMNS}
FROM events
WHERE (location::geometry && ST_MakeEnvelope(%(west)s, %(south)s, %(east)s, %(north)s, 4326)
       OR location::geometry && ST_MakeEnvelope(%(west2)s, %(south)s, %(east2)s, %(north)s, 4326))
  AND earliest_year <= %(to_year)s
  AND latest_year >= %(from_year)s
ORDER BY sitelinks DESC, wikidata_id
LIMIT %(limit)s
"""


def _wrap(lon: float) -> float:
    """Longitude in [-180, 180]; 180 stays 180 so a box can end at the antimeridian."""
    return lon if -180 <= lon <= 180 else (lon + 180) % 360 - 180


def _longitude_boxes(west: float, east: float) -> tuple[float, float, float, float]:
    """West/east of up to two boxes covering west..east, for map bounds that may wrap.

    A span of 360 degrees or more is the whole world. Otherwise both edges are wrapped
    into range; if west then lies east of east, the area crosses the antimeridian and is
    split into west..180 and -180..east. A single box is repeated.
    """
    if east - west >= 360:
        return (-180.0, 180.0, -180.0, 180.0)
    west, east = _wrap(west), _wrap(east)
    if west > east:
        return (west, 180.0, -180.0, east)
    return (west, east, west, east)


def map_events(
    conn: psycopg.Connection,
    *,
    west: float,
    south: float,
    east: float,
    north: float,
    from_year: int,
    to_year: int,
    limit: int,
) -> list[dict[str, Any]]:
    boxes = _longitude_boxes(west, east)
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            _MAP_EVENTS,
            {
                "west": boxes[0],
                "east": boxes[1],
                "west2": boxes[2],
                "east2": boxes[3],
                "south": south,
                "north": north,
                "from_year": from_year,
                "to_year": to_year,
                "limit": limit,
            },
        )
        return cursor.fetchall()
