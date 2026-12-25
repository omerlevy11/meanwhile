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
# People match only from the start of a word: inside words, "ali" would match thousands.
_NAMES_PERSON = r"people.searched_text ~ ('\m' || " + _ESCAPED_REGEX + ")"
_IN_ONE_NAME = r"one_name ~ ('\m' || " + _ESCAPED_REGEX + ")"
_IN_OWN_NAME = r"search_text(people.name) ~ ('\m' || " + _ESCAPED_REGEX + ")"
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


def _any(conditions: list[str]) -> sql.SQL:
    return sql.SQL("(" + " OR ".join(conditions) + ")")


def _all(conditions: list[sql.Composable]) -> sql.Composable:
    return sql.SQL(" AND ").join(conditions) if conditions else sql.SQL("TRUE")


# An event matches by its own name, or through one person who led in it: each word is then
# in the event's name or in one of that person's names, so "napoleon waterloo" works, and
# George III (George William Frederick) isn't "frederick the great". The order is:
# - the start of words in the event's name (see search_events), or a person called exactly
#   what was typed (Napoleon, but not Napoleon III)
# - all the words in the name a person is best known by
# - any other match through a person (Omar Nelson Bradley)
# - inside a word of the event's name
_CALLED_EXACTLY = (
    "(search_text(%(whole_name)s) = ANY (string_to_array(people.searched_text, E'\\n')))"
)
_SEARCH_WITH_PEOPLE = f"""
WITH led AS (
    SELECT events.wikidata_id,
           bool_or({_CALLED_EXACTLY}) AS called_exactly,
           bool_or(COALESCE({{known_as}}, FALSE)) AS known_as,
           array_agg(
               people.name
               ORDER BY {_CALLED_EXACTLY} DESC, COALESCE({{known_as}}, FALSE) DESC,
                        people.sitelinks DESC, people.wikidata_id
           ) AS names
    FROM people
    JOIN event_people ON event_people.person_id = people.wikidata_id
    JOIN events ON events.wikidata_id = event_people.event_id
    WHERE ({{names_person}}) AND EXISTS (
        SELECT FROM regexp_split_to_table(people.searched_text, '\n') AS one_name
        WHERE {{by_person}}
    )
    GROUP BY events.wikidata_id
), found AS (
    SELECT wikidata_id FROM events WHERE {{by_name}}
    UNION
    SELECT wikidata_id FROM led
)
SELECT {EVENT_COLUMNS},
       CASE WHEN led.names IS NULL OR ({{by_name}} AND NOT led.called_exactly)
            THEN '{{{{}}}}' ELSE led.names END AS matched_people
FROM events JOIN found USING (wikidata_id) LEFT JOIN led USING (wikidata_id)
WHERE {{filters}}
ORDER BY COALESCE({{by_name}} AND {{short_words}}, FALSE) DESC,
         CASE WHEN {{best}} OR led.called_exactly THEN 1
              WHEN led.known_as THEN 2
              WHEN led.names IS NOT NULL THEN 3
              ELSE 4 END,
         sitelinks DESC, wikidata_id
LIMIT %(limit)s OFFSET %(offset)s
"""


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
    its words, in any order, and events led by a person of that name, who is listed in
    `matched_people`; a year in it matches events that could be from that year.
    Events where every word matches the start of a word, and events dated to that very year,
    come first, so "acre" finds Acre before a massacre. Before those come events with the
    short words as whole words, so "wwi" finds World War I before WWII. For the order of
    events found through a person, see _SEARCH_WITH_PEOPLE.
    A period matches every event whose possible years overlap it, so imprecise
    dates ("19th century") are found by any year they could be.
    Only the filters that were given go into the SQL, so each query gets a plan
    for the conditions it actually has.
    """
    filters, params = _filters(from_year=from_year, to_year=to_year, region=region, country=country)
    params |= {"limit": limit, "offset": offset}
    by_name: list[sql.Composable] = []
    best: list[sql.Composable] = []
    short_words: list[sql.Composable] = []
    by_person: list[sql.Composable] = []
    known_as: list[sql.Composable] = []
    names_person: list[sql.Composable] = []
    terms = _parse_terms(text or "")
    for i, term in enumerate(terms):
        matches, best_matches, person_matches, known_matches = [], [], [], []
        names = {"word": sql.Placeholder(f"word{i}"), "year": sql.Placeholder(f"year{i}")}
        if term.word is not None:
            matches.append(_CONTAINS_WORD)
            best_matches.append(_STARTS_WORD)
            person_matches.append(_IN_ONE_NAME)
            known_matches.append(_IN_OWN_NAME)
            names_person.append(sql.SQL(_NAMES_PERSON).format(**names))
            params[f"word{i}"] = term.word
        if term.year is not None:
            matches.append(_IN_YEAR)
            best_matches.append(_DATED_TO_YEAR)
            known_matches.append(_IN_YEAR)
            params[f"year{i}"] = term.year
        by_name.append(_any(matches).format(**names))
        best.append(_any(best_matches).format(**names))
        by_person.append(_any(matches + person_matches).format(**names))
        known_as.append(_any(known_matches).format(**names))
        if term.word is not None and term.year is None and len(term.word) <= _SHORT_WORD:
            short_words.append(sql.SQL(_IS_WORD).format(**names))
    params["whole_name"] = " ".join(term.word for term in terms if term.word and not term.year)
    if names_person:
        query = sql.SQL(_SEARCH_WITH_PEOPLE).format(
            by_person=_all(by_person),
            known_as=_all(known_as),
            names_person=sql.SQL(" OR ").join(names_person),
            by_name=_all(by_name),
            filters=_all(filters),
            short_words=_all(short_words) if short_words else sql.SQL("FALSE"),
            best=_all(best),
        )
    else:
        rank = sql.SQL("({}) DESC, ").format(_all(best)) if best else sql.SQL("")
        query = sql.SQL(
            "SELECT " + EVENT_COLUMNS + ", '{{}}'::text[] AS matched_people"
            " FROM events WHERE {where}"
            " ORDER BY {rank}sitelinks DESC, wikidata_id"
            " LIMIT %(limit)s OFFSET %(offset)s"
        ).format(where=_all(filters + by_name), rank=rank)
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
        "SELECT " + EVENT_COLUMNS + ", '{{}}'::text[] AS matched_people FROM events WHERE {where}"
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
SELECT link, quote, quote_article, {EVENT_COLUMNS}
FROM (
    SELECT CASE kind WHEN 'cause' THEN 'causes' ELSE 'before' END AS link, from_event AS other,
           quote, quote_article
    FROM event_connections
    WHERE to_event = %(wikidata_id)s AND kind IN ('cause', 'precedes')
    UNION ALL
    SELECT CASE kind WHEN 'cause' THEN 'results' ELSE 'after' END, to_event,
           quote, quote_article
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


_EVENTS_BY_ID = f"""
SELECT {EVENT_COLUMNS} FROM events WHERE wikidata_id = ANY (%(ids)s) AND label IS NOT NULL
"""


def named_events(conn: psycopg.Connection, ids: list[str]) -> list[dict[str, Any]]:
    """Those of the events that exist and have an English name, in no particular order."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_EVENTS_BY_ID, {"ids": ids})
        return cursor.fetchall()


def namesakes(conn: psycopg.Connection, ids: list[str]) -> list[dict[str, Any]]:
    """The years of other events called the same as one of these; `asked` says which."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "SELECT event.wikidata_id AS asked, other.earliest_year, other.latest_year"
            " FROM events AS event JOIN events AS other"
            " ON lower(other.label) = lower(event.label) AND other.wikidata_id <> event.wikidata_id"
            " WHERE event.wikidata_id = ANY (%(ids)s)",
            {"ids": ids},
        )
        return cursor.fetchall()


_CAUSES_AND_RESULTS = f"""
SELECT asked, link, quote, quote_article, {EVENT_COLUMNS}
FROM (
    SELECT to_event AS asked, 'cause' AS link, from_event AS other, quote, quote_article
    FROM event_connections
    WHERE to_event = ANY (%(ids)s) AND kind = 'cause'
    UNION ALL
    SELECT from_event, 'result', to_event, quote, quote_article
    FROM event_connections
    WHERE from_event = ANY (%(ids)s) AND kind = 'cause'
) AS links
JOIN events ON wikidata_id = other
WHERE label IS NOT NULL
"""


def causes_and_results(conn: psycopg.Connection, ids: list[str]) -> list[dict[str, Any]]:
    """The stated causes and results of several events; `asked` says whose, `link` which."""
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_CAUSES_AND_RESULTS, {"ids": ids})
        return cursor.fetchall()


# Nothing that began after an event caused it, and nothing that was over before it began
# resulted from it. "What led to it" therefore gets wrong answers from after the event, and
# "what did it lead to" from before. The best known events nearby in time and place come first.
_WRONG_OPTIONS = f"""
SELECT {EVENT_COLUMNS}
FROM events
WHERE {{impossible}} AND label IS NOT NULL AND NOT wikidata_id = ANY (%(linked)s)
ORDER BY {{near}} AND regions && %(regions)s::text[] DESC, {{near}} DESC,
         sitelinks DESC, wikidata_id
LIMIT %(limit)s
"""
_WRONG_CAUSES = _WRONG_OPTIONS.format(
    impossible="earliest_year > %(latest_year)s",
    near="earliest_year <= %(latest_year)s + %(years)s",
)
_WRONG_RESULTS = _WRONG_OPTIONS.format(
    impossible="latest_year < %(earliest_year)s",
    near="latest_year >= %(earliest_year)s - %(years)s",
)


def wrong_options(
    conn: psycopg.Connection,
    link: str,
    *,
    earliest_year: int,
    latest_year: int,
    regions: list[str],
    linked: list[str],
    years: int,
    limit: int,
) -> list[dict[str, Any]]:
    """Events whose dates rule them out as a cause (or a result) of an event of these years.

    `linked` are left out all the same: the source states them, whatever their dates say.
    """
    params = {
        "earliest_year": earliest_year,
        "latest_year": latest_year,
        "regions": regions,
        "linked": linked,
        "years": years,
        "limit": limit,
    }
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(_WRONG_CAUSES if link == "cause" else _WRONG_RESULTS, params)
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
