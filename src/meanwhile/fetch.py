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

ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "meanwhile/0.1 (https://github.com/omerlevy11/meanwhile)"
PAGE_SIZE = 2500

Binding = dict[str, dict[str, str]]
Record = dict[str, Any]


@dataclass(frozen=True)
class EventType:
    name: str
    qid: str
    limit: int


# The most-linked items of each type, capped so battles don't crowd out the rest.
EVENT_TYPES: tuple[EventType, ...] = (
    EventType("battle", "Q178561", 5000),
    EventType("treaty", "Q131569", 1500),
    EventType("earthquake", "Q7944", 1500),
    EventType("siege", "Q188055", 1200),
    EventType("disease outbreak", "Q3241045", 800),
    EventType("massacre", "Q3199915", 800),
    EventType("natural disaster", "Q8065", 600),
    EventType("revolution", "Q10931", 150),
    EventType("political crisis", "Q3002772", 100),
    EventType("volcanic eruption", "Q7692360", 100),
    EventType("famine", "Q168247", 50),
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
    return f"""SELECT ?e ?eLabel ?eDescription ?sitelinks
       ?pitTime ?pitPrec ?pitCal ?startTime ?startPrec ?startCal ?endTime ?endPrec ?endCal
       ?coord ?locCoord ?countryLabel ?continentLabel ?article
WHERE {{
  {{
    SELECT ?e ?sitelinks WHERE {{
      ?e wdt:P31 wd:{event_type.qid} ; wikibase:sitelinks ?sitelinks .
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
  OPTIONAL {{ ?e wdt:P276/wdt:P625 ?locCoord }}
  OPTIONAL {{ ?e wdt:P17 ?country . OPTIONAL {{ ?country wdt:P30 ?continent }} }}
  OPTIONAL {{ ?article schema:about ?e ; schema:isPartOf <https://en.wikipedia.org/> }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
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


def merge_bindings(rows: Iterable[Binding], event_type: str) -> list[Record]:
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
        start = _best(point_in_time) or _best(starts)
        if start is None:
            continue
        coordinates = next(
            (p for r in item_rows if (p := _point(_value(r, "coord")))), None
        ) or next((p for r in item_rows if (p := _point(_value(r, "locCoord")))), None)
        records.append(
            {
                "qid": qid,
                "label": label if (label := _value(first, "eLabel")) != qid else None,
                "description": _value(first, "eDescription"),
                "event_type": event_type,
                "sitelinks": int(_value(first, "sitelinks") or 0),
                "start": start,
                "end": None
                if point_in_time
                else _best(t for r in item_rows if (t := _time(r, "end"))),
                "coordinates": coordinates,
                "countries": sorted({v for r in item_rows if (v := _value(r, "countryLabel"))}),
                "continents": sorted({v for r in item_rows if (v := _value(r, "continentLabel"))}),
                "wikipedia_url": _value(first, "article"),
            }
        )
    return records


def run_sparql(query: str, retries: int = 4) -> list[Binding]:
    """POST a query to the Wikidata Query Service, backing off on 429/5xx."""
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
            for record in merge_bindings(rows, event_type.name):
                records.setdefault(record["qid"], record)
    return list(records.values())


def write_snapshot(records: Iterable[Record], path: Path) -> None:
    """Write one JSON object per line, sorted by QID, so diffs stay readable."""
    ordered = sorted(records, key=lambda record: int(record["qid"][1:]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in ordered:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
