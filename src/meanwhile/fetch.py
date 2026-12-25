"""Fetch historical events from the Wikidata Query Service into a JSONL snapshot.

The snapshot (CC0 data) is committed to the repository, so the import and CI
never need network access. Re-run this only to refresh the data:

    python -m meanwhile fetch data/events.jsonl

Values are kept exactly as Wikidata returns them; interpretation (BCE years,
precision, calendars) happens at import time in meanwhile.dates.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from meanwhile.importer import regions_for

ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "meanwhile/0.1 (https://github.com/omerlevy11/meanwhile)"
PAGE_SIZE = 1000
ALIAS_BATCH_SIZE = 500

Binding = dict[str, dict[str, str]]
Record = dict[str, Any]


@dataclass(frozen=True)
class EventType:
    name: str
    qid: str
    limit: int
    subclasses: bool = False  # also items of narrower types: a "world war" is a "war"
    min_sitelinks: int = 0
    lasting: bool = False  # took place over time, so a start and end say more than a point


def _major(name: str, qid: str) -> EventType:
    """Every well-known item of a broad type. The floor keeps out the long tail."""
    return EventType(name, qid, limit=2500, subclasses=True, min_sitelinks=20, lasting=True)


# The most-linked items of each type, capped so battles don't crowd out the rest, then the
# major events of broader types. An item keeps the first type that lists it, so specific
# types come before general ones.
EVENT_TYPES: tuple[EventType, ...] = (
    EventType("battle", "Q178561", 5000),
    EventType("treaty", "Q131569", 1500),
    EventType("earthquake", "Q7944", 1500),
    EventType("siege", "Q188055", 1200),
    EventType("disease outbreak", "Q3241045", 800),
    EventType("massacre", "Q3199915", 800),
    EventType("natural disaster", "Q8065", 600),
    EventType("revolution", "Q10931", 150, lasting=True),
    EventType("political crisis", "Q3002772", 100, lasting=True),
    EventType("volcanic eruption", "Q7692360", 100),
    EventType("famine", "Q168247", 50),
    _major("war", "Q198"),
    _major("war", "Q104212151"),  # series of wars, e.g. the Crusades
    _major("genocide", "Q41397"),
    _major("assassination", "Q3882219"),
    _major("terrorist attack", "Q2223653"),
    _major("battle", "Q178561"),  # naval battles and other narrower types
    _major("coup", "Q45382"),
    _major("rebellion", "Q124734"),
    _major("bombing", "Q4688003"),
    _major("military campaign", "Q831663"),
    _major("invasion", "Q467011"),
    _major("military operation", "Q645883"),
    _major("peace conference", "Q7157512"),
    _major("declaration of independence", "Q1464916"),
    _major("dissolution of a state", "Q18603729"),
    _major("economic crisis", "Q290178"),
    _major("political scandal", "Q934744"),
    _major("mass migration", "Q177626"),
    _major("nuclear test", "Q210112"),
    _major("shipwreck", "Q906512"),
    _major("city fire", "Q838718"),
    _major("mass murder", "Q750215"),
    _major("disaster", "Q3839081"),
    _major("protest", "Q273120"),
    _major("reform", "Q900406"),
    _major("historical event", "Q13418847"),
)

_POINT = re.compile(r"^Point\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)$")


def _time_block(prop: str, var: str) -> str:
    return f"""
  OPTIONAL {{
    ?e p:{prop} ?{var}St .
    ?{var}St psv:{prop} [ wikibase:timeValue ?{var}Time ;
                         wikibase:timePrecision ?{var}Prec ;
                         wikibase:timeCalendarModel ?{var}Cal ] ;
             wikibase:rank ?{var}Rank .
    FILTER(?{var}Rank != wikibase:DeprecatedRank)
  }}"""


def build_query(event_type: EventType, offset: int, page_size: int) -> str:
    """One page of items of a type, most-linked first, with every field we keep."""
    type_path = "wdt:P31/wdt:P279*" if event_type.subclasses else "wdt:P31"
    floor = (
        f"\n      FILTER(?sitelinks >= {event_type.min_sitelinks})"
        if event_type.min_sitelinks
        else ""
    )
    return f"""SELECT ?e ?eLabel ?eDescription ?sitelinks
       ?pitTime ?pitPrec ?pitCal ?startTime ?startPrec ?startCal ?endTime ?endPrec ?endCal
       ?coord ?loc ?locCoord ?locContinentLabel ?countryLabel ?continentLabel ?article
WHERE {{
  {{
    SELECT DISTINCT ?e ?sitelinks WHERE {{
      ?e {type_path} wd:{event_type.qid} ; wikibase:sitelinks ?sitelinks .{floor}
      FILTER EXISTS {{ ?e wdt:P585|wdt:P580 [] }}
    }}
    ORDER BY DESC(?sitelinks) ?e
    LIMIT {page_size}
    OFFSET {offset}
  }}
{_time_block("P585", "pit")}
{_time_block("P580", "start")}
{_time_block("P582", "end")}
  OPTIONAL {{ ?e wdt:P625 ?coord }}
  OPTIONAL {{
    ?e wdt:P276 ?loc .
    OPTIONAL {{ ?loc wdt:P625 ?locCoord }}
    OPTIONAL {{
      {{ ?loc wdt:P30 ?locContinent }}
      UNION {{ ?loc wdt:P31 wd:Q5107 . BIND(?loc AS ?locContinent) }}
      UNION {{ ?loc wdt:P17/wdt:P30 ?locContinent . FILTER NOT EXISTS {{ ?loc wdt:P30 [] }} }}
    }}
  }}
  OPTIONAL {{ ?e wdt:P17 ?country . OPTIONAL {{ ?country wdt:P30 ?continent }} }}
  OPTIONAL {{ ?article schema:about ?e ; schema:isPartOf <https://en.wikipedia.org/> }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,mul". }}
}}"""


def _value(row: Binding, name: str) -> str | None:
    cell = row.get(name)
    return cell["value"] if cell else None


def _time(row: Binding, var: str) -> dict[str, Any] | None:
    value, precision = _value(row, f"{var}Time"), _value(row, f"{var}Prec")
    if value is None or precision is None:
        return None
    return {"time": value, "precision": int(precision), "calendar": _value(row, f"{var}Cal")}


def _point(text: str | None) -> dict[str, float] | None:
    match = _POINT.match(text or "")
    if match is None:
        return None
    return {"lon": float(match.group(1)), "lat": float(match.group(2))}


def _year(time_value: dict[str, Any]) -> int:
    text: str = time_value["time"]
    sign = -1 if text.startswith("-") else 1
    return sign * int(text.lstrip("+-").split("-", 1)[0])


def _best(times: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Most precise first, then earliest; deterministic when values disagree."""
    candidates = list(times)
    if not candidates:
        return None
    return min(candidates, key=lambda t: (-t["precision"], _year(t), t["time"]))


def _continents(rows: list[Binding], place: str, continent: str) -> dict[str, set[str]]:
    """Continent labels of each country or location of an item."""
    found: dict[str, set[str]] = {}
    for row in rows:
        name = _value(row, place)
        if name is None:
            continue
        labels = found.setdefault(name, set())
        if label := _value(row, continent):
            labels.add(label)
    for labels in found.values():
        # The Russian Empire is "Eurasia, North America" because of Alaska, which would put
        # Napoleon's invasion of Russia in North America.
        if "Eurasia" in labels:
            labels.discard("North America")
    return found


def _place(rows: list[Binding]) -> dict[str, Any]:
    """Coordinates, countries and continents of one item.

    Continents come from its countries and its locations: Wikidata's only country for
    World War II is Japan. When its locations add two or more continents, the countries are
    a small part of the answer and are left out as unknown. (One more is often a border
    case, such as Egypt's Sinai.) A location on several continents, such as the Middle
    East, is vague, so it counts only when nothing else is known.
    """
    by_country = _continents(rows, "countryLabel", "continentLabel")
    by_location = _continents(rows, "loc", "locContinentLabel")
    of_countries = set[str]().union(*by_country.values())
    exact = {
        regions[0]
        for labels in by_location.values()
        if len(regions := regions_for(sorted(labels))) == 1
    }
    partial = len(exact - set(regions_for(sorted(of_countries)))) >= 2
    continents = of_countries | exact
    if not regions_for(sorted(continents)):
        continents = continents.union(*by_location.values())

    coordinates = next((p for r in rows if (p := _point(_value(r, "coord")))), None)
    if coordinates is None and len(by_location) == 1:
        # One of several locations would be an arbitrary point.
        coordinates = next((p for r in rows if (p := _point(_value(r, "locCoord")))), None)
    return {
        "coordinates": coordinates,
        "countries": [] if partial else sorted(by_country),
        "continents": sorted(continents),
    }


def merge_bindings(rows: Iterable[Binding], event_type: str, lasting: bool = False) -> list[Record]:
    """Collapse the one-row-per-combination SPARQL result into one record per item."""
    grouped: dict[str, list[Binding]] = {}
    for row in rows:
        qid = row["e"]["value"].rsplit("/", 1)[-1]
        grouped.setdefault(qid, []).append(row)

    records = []
    for qid, item_rows in grouped.items():
        first = item_rows[0]
        point_in_time = [t for r in item_rows if (t := _time(r, "pit"))]
        starts = [t for r in item_rows if (t := _time(r, "start"))]
        ends = [t for r in item_rows if (t := _time(r, "end"))]
        # World War I also has the point in time "11 November 1918". For a treaty the point
        # is the signing, and the range is how long it was in force.
        ranged = not point_in_time or (lasting and bool(starts and ends))
        start = _best(starts if ranged else point_in_time)
        if start is None:
            continue
        records.append(
            {
                "qid": qid,
                "label": label if (label := _value(first, "eLabel")) != qid else None,
                "description": _value(first, "eDescription"),
                "event_type": event_type,
                "sitelinks": int(_value(first, "sitelinks") or 0),
                "start": start,
                "end": _best(ends) if ranged else None,
                **_place(item_rows),
                "wikipedia_url": _value(first, "article"),
            }
        )
    return records


def run_sparql(query: str, retries: int = 4) -> list[Binding]:
    """POST a query to the Wikidata Query Service, backing off on 429/5xx.

    A query that times out while streaming still answers 200, with the JSON cut off.
    """
    body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
    request = urllib.request.Request(
        ENDPOINT,
        data=body,
        headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"},
    )
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                result: dict[str, Any] = json.load(response)
                bindings: list[Binding] = result["results"]["bindings"]
                return bindings
        except urllib.error.HTTPError as error:
            if attempt == retries or (error.code != 429 and error.code < 500):
                raise
            time.sleep(int(error.headers.get("Retry-After") or 2**attempt * 5))
        except json.JSONDecodeError:
            if attempt == retries:
                raise
            time.sleep(2**attempt * 5)
    raise AssertionError("unreachable")


def fetch_all(
    event_types: Iterable[EventType],
    run_query: Callable[[str], list[Binding]] = run_sparql,
    page_size: int = PAGE_SIZE,
) -> list[Record]:
    """Fetch every type page by page; an item listed under two types keeps the first."""
    records: dict[str, Record] = {}
    for event_type in event_types:
        for offset in range(0, event_type.limit, page_size):
            size = min(page_size, event_type.limit - offset)
            rows = run_query(build_query(event_type, offset, size))
            if not rows:
                break
            for record in merge_bindings(rows, event_type.name, event_type.lasting):
                records.setdefault(record["qid"], record)
    return list(records.values())


def fetch_aliases(
    records: list[Record],
    run_query: Callable[[str], list[Binding]] = run_sparql,
    batch_size: int = ALIAS_BATCH_SIZE,
) -> None:
    """Add each record's English alternative names, e.g. "WW2" for World War II."""
    names: dict[str, set[str]] = {record["qid"]: set() for record in records}
    qids = list(names)
    for i in range(0, len(qids), batch_size):
        values = " ".join(f"wd:{qid}" for qid in qids[i : i + batch_size])
        query = (
            f"SELECT ?e ?alias WHERE {{ VALUES ?e {{ {values} }} "
            '?e skos:altLabel ?alias . FILTER(LANG(?alias) = "en") }'
        )
        for row in run_query(query):
            names[row["e"]["value"].rsplit("/", 1)[-1]].add(row["alias"]["value"])
    for record in records:
        record["aliases"] = sorted(names[record["qid"]])


def write_snapshot(records: Iterable[Record], path: Path) -> None:
    """Write one JSON object per line, sorted by QID, so diffs stay readable."""
    ordered = sorted(records, key=lambda record: int(record["qid"][1:]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in ordered:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
