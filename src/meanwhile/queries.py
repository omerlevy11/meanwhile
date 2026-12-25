"""Hand-written, parameterized SQL for the API."""

import re
from dataclasses import dataclass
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
_ESCAPED_REGEX = r"regexp_replace(search_text({word}), '([^[:alnum:]])', '\\\1', 'g')"
_CONTAINS_WORD = _SEARCHED_TEXT + " LIKE '%%' || " + _ESCAPED_LIKE + " || '%%'"
_STARTS_WORD = _SEARCHED_TEXT + r" ~ ('\m' || " + _ESCAPED_REGEX + ")"
_IS_WORD = _SEARCHED_TEXT + r" ~ ('\m' || " + _ESCAPED_REGEX + r" || '\M')"
_SHORT_WORD = 3  # letters; a word this short starts too many others to say much
_IN_YEAR = "(earliest_year <= {year} AND latest_year >= {year})"
_DATED_TO_YEAR = "(earliest_year = {year} OR latest_year = {year})"

# The fewest letter edits between a searched word and any word of the name.
_EDITS = (
    "SELECT min(levenshtein_less_equal(name_word, search_text({word}), {max_edits}))"
    " FROM regexp_split_to_table(" + _SEARCHED_TEXT + ", '[^[:alnum:]]+') AS name_word"
)
_LONGEST_TYPO = 30  # levenshtein rejects very long input, and no name has such words


@dataclass(frozen=True)
class _Term:
    """One part of the search text: a word, a year, or a number that could be either."""

    word: str | None
    year: int | None


_ERA_YEAR = re.compile(r"([0-9]{1,4})(bce?|ce|ad)", re.IGNORECASE)


def _parse_terms(text: str) -> list[_Term]:
    """Split search text into terms, so "Cannae, 216 BCE" is a word and the year -215.

    A number with an era is a year. Without one, 3 or 4 digits are a year CE or part of
    a name; fewer are only part of a name, because "2" is rarely meant as the year 2.
    """
    terms: list[_Term] = []
    words = [word for part in text.split() if (word := part.strip(",;"))]
    while words:
        word = words.pop(0)
        era = words[0].replace(".", "") if words else ""
        if match := _ERA_YEAR.fullmatch(word + era):
            if word.isdecimal():
                words.pop(0)  # the era was a word of its own
        else:
            match = _ERA_YEAR.fullmatch(word.replace(".", ""))
        if match and (number := int(match[1])):
            is_bce = match[2].lower().startswith("b")
            terms.append(_Term(word=None, year=1 - number if is_bce else number))
        elif re.fullmatch("[0-9]{3,4}", word) and int(word):
            terms.append(_Term(word=word, year=int(word)))
        else:
            terms.append(_Term(word=word, year=None))
    return terms


def _max_edits(word: str) -> int:
    """How many letters of a word may be wrong. Swapping two letters counts as two."""
    if len(word) < 4 or len(word) > _LONGEST_TYPO or not word.isalpha():
        return 0
    return 1 if len(word) < 6 else 2


def _filters(
    *,
    from_year: int | None,
    to_year: int | None,
    region: str | None,
    country: str | None,
) -> tuple[list[sql.Composable], dict[str, Any]]:
    conditions: list[sql.Composable] = []
    params: dict[str, Any] = {}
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
    return conditions, params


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
    its words, in any order; a year in it matches events that could be from that year.
    Events where every word matches the start of a word, and events dated to that very year,
    come first, so "acre" finds Acre before a massacre. Before those come events with the
    short words as whole words, so "wwi" finds World War I before WWII.
    A period matches every event whose possible years overlap it, so imprecise
    dates ("19th century") are found by any year they could be.
    Only the filters that were given go into the SQL, so each query gets a plan
    for the conditions it actually has.
    """
    conditions, params = _filters(
        from_year=from_year, to_year=to_year, region=region, country=country
    )
    params |= {"limit": limit, "offset": offset}
    best: list[sql.Composable] = []
    short_words: list[sql.Composable] = []
    for i, term in enumerate(_parse_terms(text or "")):
        matches, best_matches = [], []
        names = {"word": sql.Placeholder(f"word{i}"), "year": sql.Placeholder(f"year{i}")}
        if term.word is not None:
            matches.append(_CONTAINS_WORD)
            best_matches.append(_STARTS_WORD)
            params[f"word{i}"] = term.word
        if term.year is not None:
            matches.append(_IN_YEAR)
            best_matches.append(_DATED_TO_YEAR)
            params[f"year{i}"] = term.year
        conditions.append(sql.SQL("(" + " OR ".join(matches) + ")").format(**names))
        best.append(sql.SQL("(" + " OR ".join(best_matches) + ")").format(**names))
        if term.word is not None and term.year is None and len(term.word) <= _SHORT_WORD:
            short_words.append(sql.SQL(_IS_WORD).format(**names))
    where = sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("TRUE")
    rank = sql.SQL("").join(
        sql.SQL("({}) DESC, ").format(sql.SQL(" AND ").join(group))
        for group in (short_words, best)
        if group
    )
    query = sql.SQL(
        "SELECT " + EVENT_COLUMNS + " FROM events WHERE {where}"
        " ORDER BY {rank}sitelinks DESC, wikidata_id"
        " LIMIT %(limit)s OFFSET %(offset)s"
    ).format(where=where, rank=rank)
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def similar_events(
    conn: psycopg.Connection,
    *,
    text: str,
    from_year: int | None,
    to_year: int | None,
    region: str | None,
    country: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Events whose names are a few letters away from `text`, closest first.

    For text that search_events finds nothing for. Years and filters must still match.
    """
    conditions, params = _filters(
        from_year=from_year, to_year=to_year, region=region, country=country
    )
    params["limit"] = limit
    edits: list[sql.Composable] = []
    for i, term in enumerate(_parse_terms(text)):
        names = {
            "word": sql.Placeholder(f"word{i}"),
            "year": sql.Placeholder(f"year{i}"),
            "max_edits": sql.Placeholder(f"max_edits{i}"),
        }
        matches = []
        if term.year is not None:
            matches.append(_IN_YEAR)
            params[f"year{i}"] = term.year
        if term.word is not None:
            matches.append(_CONTAINS_WORD)
            params[f"word{i}"] = term.word
            if max_edits := _max_edits(term.word):
                params[f"max_edits{i}"] = max_edits
                matches.append("(" + _EDITS + ") <= {max_edits}")
                edits.append(
                    sql.SQL(
                        "CASE WHEN " + _CONTAINS_WORD + " THEN 0 ELSE (" + _EDITS + ") END"
                    ).format(**names)
                )
        conditions.append(sql.SQL("(" + " OR ".join(matches) + ")").format(**names))
    if not edits:
        return []
    query = sql.SQL(
        "SELECT " + EVENT_COLUMNS + " FROM events WHERE {where}"
        " ORDER BY {edits}, sitelinks DESC, wikidata_id LIMIT %(limit)s"
    ).format(where=sql.SQL(" AND ").join(conditions), edits=sql.SQL(" + ").join(edits))
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, params)
        return cursor.fetchall()


def countries(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Every country name in the data with its number of events, most events first."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "SELECT country AS name, count(*) AS events"
            " FROM events CROSS JOIN LATERAL unnest(countries) AS c(country)"
            " GROUP BY country ORDER BY count(*) DESC, country"
        )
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


# Connections leave out events with no English name: a bare QID teaches nothing.
_IN_TIME_ORDER = "earliest_year, start_month NULLS FIRST, start_day NULLS FIRST, wikidata_id"

_LINKED_EVENTS = f"""
SELECT link, {EVENT_COLUMNS}
FROM (
    SELECT CASE kind WHEN 'cause' THEN 'causes' ELSE 'before' END AS link, from_event AS other
    FROM event_connections
    WHERE to_event = %(wikidata_id)s AND kind IN ('cause', 'precedes')
    UNION ALL
    SELECT CASE kind WHEN 'cause' THEN 'results' ELSE 'after' END, to_event
    FROM event_connections
    WHERE from_event = %(wikidata_id)s AND kind IN ('cause', 'precedes')
) AS links
JOIN events ON wikidata_id = other
WHERE label IS NOT NULL
ORDER BY {_IN_TIME_ORDER}
"""


def linked_events(conn: psycopg.Connection, wikidata_id: str) -> list[dict[str, Any]]:
    """Causes, results and what came before and after; `link` says which."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_LINKED_EVENTS, {"wikidata_id": wikidata_id})
        return cursor.fetchall()


# UNION drops wholes that were already found, so a circle in the data ends.
_WHOLES = f"""
WITH RECURSIVE wholes AS (
    SELECT to_event FROM event_connections
    WHERE from_event = %(wikidata_id)s AND kind = 'part_of'
    UNION
    SELECT c.to_event FROM wholes AS w
    JOIN event_connections AS c ON c.from_event = w.to_event AND c.kind = 'part_of'
)
SELECT EXISTS (
           SELECT FROM event_connections
           WHERE from_event = %(wikidata_id)s AND kind = 'part_of' AND to_event = wikidata_id
       ) AS direct,
       {EVENT_COLUMNS}
FROM wholes
JOIN events ON wikidata_id = to_event
WHERE label IS NOT NULL AND wikidata_id <> %(wikidata_id)s
ORDER BY latest_year - earliest_year, {_IN_TIME_ORDER}
"""


def wholes(conn: psycopg.Connection, wikidata_id: str) -> list[dict[str, Any]]:
    """Everything the event belongs to, the shortest first; `direct` marks the closest ones."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_WHOLES, {"wikidata_id": wikidata_id})
        return cursor.fetchall()


_PARTS = f"""
SELECT * FROM (
    SELECT count(*) OVER () AS total, sitelinks, {EVENT_COLUMNS}
    FROM event_connections
    JOIN events ON wikidata_id = from_event
    WHERE to_event = %(wikidata_id)s AND kind = 'part_of' AND label IS NOT NULL
    ORDER BY sitelinks DESC, wikidata_id
    LIMIT %(limit)s
) AS notable
ORDER BY {_IN_TIME_ORDER}
"""


def parts(conn: psycopg.Connection, wikidata_id: str, *, limit: int) -> list[dict[str, Any]]:
    """The most notable events that belong directly to this one, in order of time."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_PARTS, {"wikidata_id": wikidata_id, "limit": limit})
        return cursor.fetchall()


# The first and last day an event may have started, as numbers that sort (June 1815 is
# 18150601 to 18150631), so two events are in order only when their dates really say so.
_FIRST_DAY = "start_year * 10000 + coalesce(start_month, 1) * 100 + coalesce(start_day, 1)"
_LAST_DAY = "start_year * 10000 + coalesce(start_month, 12) * 100 + coalesce(start_day, 31)"

_NEIGHBORS = f"""
WITH this AS (
    SELECT {_FIRST_DAY} AS first_day, {_LAST_DAY} AS last_day
    FROM events
    WHERE wikidata_id = %(wikidata_id)s AND start_precision >= 'year'
), others AS (
    SELECT CASE WHEN {_LAST_DAY} < this.first_day THEN 'before' ELSE 'after' END AS side,
           {_FIRST_DAY} AS first_day, sitelinks, {EVENT_COLUMNS}
    FROM this
    CROSS JOIN event_connections
    JOIN events ON wikidata_id = from_event
    WHERE to_event = %(within)s AND kind = 'part_of' AND from_event <> %(wikidata_id)s
      AND label IS NOT NULL AND start_precision >= 'year'
      AND ({_LAST_DAY} < this.first_day OR {_FIRST_DAY} > this.last_day)
), ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY side
        ORDER BY CASE side WHEN 'before' THEN -first_day ELSE first_day END,
                 sitelinks DESC, wikidata_id
    ) AS rank
    FROM others
)
SELECT * FROM ranked WHERE rank <= %(each_side)s ORDER BY first_day, wikidata_id
"""


def neighbors(
    conn: psycopg.Connection, wikidata_id: str, *, within: str, each_side: int
) -> list[dict[str, Any]]:
    """The events closest in time that belong to the same one; `side` is before or after."""
    params = {"wikidata_id": wikidata_id, "within": within, "each_side": each_side}
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_NEIGHBORS, params)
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
