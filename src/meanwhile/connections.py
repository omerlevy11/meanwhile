"""Fetch how the events of a snapshot are connected, from Wikidata, into a JSONL file.

    python -m meanwhile fetch-connections data/events.jsonl data/connections.jsonl

Every connection is a statement on Wikidata (CC0); none is guessed. Each has a direction:
`from` is a part of `to`, a cause of `to`, or came just before `to`.
"""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple

from meanwhile.fetch import Binding, run_sparql
from meanwhile.importer import record_to_row

BATCH_SIZE = 500
# A country is part of its treaties and alliances, but what happened in it isn't.
COUNTRY_TYPES = "wd:Q6256 wd:Q3624078 wd:Q3024240"  # country, sovereign state, historical country
MAX_MISSING_LEVELS = 3  # how many wholes in a row may be missing from our data


class Connection(NamedTuple):
    kind: str
    source: str
    target: str


# Wikidata states each connection on either side: "Waterloo is part of the Hundred Days", or
# "the Hundred Days has the part Waterloo". True means the statement reads backwards.
_PROPERTIES = {
    "P361": ("part_of", False),
    "P527": ("part_of", True),  # has part
    "P1542": ("cause", False),  # has effect
    "P1536": ("cause", False),  # immediate cause of
    "P1537": ("cause", False),  # contributing factor of
    "P828": ("cause", True),  # has cause
    "P1478": ("cause", True),  # has immediate cause
    "P1479": ("cause", True),  # has contributing factor
    "P156": ("precedes", False),  # followed by
    "P155": ("precedes", True),  # follows
}
_KINDS = ("part_of", "cause", "precedes")  # most telling first

RunQuery = Callable[[str], list[Binding]]


def _statements(
    qids: Iterable[str], properties: Iterable[str], run_query: RunQuery
) -> set[Connection]:
    found = set()
    ordered = sorted(qids)
    for i in range(0, len(ordered), BATCH_SIZE):
        items = " ".join(f"wd:{qid}" for qid in ordered[i : i + BATCH_SIZE])
        wanted = " ".join(f"wdt:{prop}" for prop in properties)
        # Without the hint the optimizer starts from every statement, and times out.
        query = (
            'SELECT ?e ?p ?other WHERE { hint:Query hint:optimizer "None" . '
            f"VALUES ?e {{ {items} }} VALUES ?p {{ {wanted} }} "
            "?e ?p ?other . FILTER(isIRI(?other)) FILTER NOT EXISTS { "
            f"VALUES ?country {{ {COUNTRY_TYPES} }} ?other wdt:P31 ?country }} }}"
        )
        for row in run_query(query):
            item, prop, other = (row[k]["value"].rsplit("/", 1)[-1] for k in ("e", "p", "other"))
            kind, backwards = _PROPERTIES[prop]
            if other.startswith("Q"):  # an unknown value is an IRI too, but not an item
                found.add(
                    Connection(kind, other, item) if backwards else Connection(kind, item, other)
                )
    return found


def _wholes(
    statements: set[Connection], known: set[str], run_query: RunQuery
) -> dict[str, set[str]]:
    """The closest known events each known event is part of.

    Waterloo may be part of a campaign we don't have, which is part of a war we do have.
    """
    direct: dict[str, set[str]] = defaultdict(set)
    asked = set(known)
    for _ in range(MAX_MISSING_LEVELS + 1):
        for part in statements:
            direct[part.source].add(part.target)
        missing = {whole for wholes in direct.values() for whole in wholes} - asked
        if not missing:
            break
        asked |= missing
        statements = _statements(missing, ["P361"], run_query)

    closest: dict[str, set[str]] = {}
    for qid in known:
        found, seen, queue = set(), {qid}, [qid]
        while queue:
            for whole in direct.get(queue.pop(), set()) - seen:
                seen.add(whole)
                if whole in known:
                    found.add(whole)
                else:
                    queue.append(whole)
        closest[qid] = found
    return closest


def _without_shortcuts(wholes: dict[str, set[str]]) -> dict[str, set[str]]:
    """Drop the war from a battle that is also part of a campaign in that war."""

    def all_above(qid: str) -> set[str]:
        seen: set[str] = set()
        queue = [qid]
        while queue:
            above = wholes.get(queue.pop(), set()) - seen
            seen |= above
            queue.extend(above)
        return seen

    above = {whole: all_above(whole) for found in wholes.values() for whole in found}
    return {
        part: {w for w in found if not any(w in above[other] for other in found - {w})}
        for part, found in wholes.items()
    }


def _dates_agree(connection: Connection, rows: dict[str, dict[str, Any]]) -> bool:
    """Whether the years allow it. Wikidata has battles outside the years of their war."""
    source, target = rows[connection.source], rows[connection.target]
    if connection.kind == "part_of":
        # Without an end date we don't know when the whole was over.
        ended = target["end_year"] is not None
        in_time = not ended or source["earliest_year"] <= target["latest_year"]
        return in_time and bool(source["latest_year"] >= target["earliest_year"])
    return bool(source["earliest_year"] <= target["latest_year"])


def fetch_connections(
    events: Iterable[dict[str, Any]], run_query: RunQuery = run_sparql
) -> list[dict[str, str]]:
    """Every connection between two of the events, once, with one kind per pair."""
    rows = {row["wikidata_id"]: row for event in events if (row := record_to_row(event))}
    known = set(rows)
    statements = _statements(known, _PROPERTIES, run_query)

    wholes = _wholes({s for s in statements if s.kind == "part_of"}, known, run_query)
    found = {s for s in statements if s.kind != "part_of" and {s.source, s.target} <= known}
    found |= {Connection("part_of", part, whole) for part, up in wholes.items() for whole in up}
    found = {
        s
        for s in found
        if s.source != s.target
        and Connection(s.kind, s.target, s.source) not in found  # can't both be true
        and _dates_agree(s, rows)
    }

    wholes = defaultdict(set)
    for s in found:
        if s.kind == "part_of":
            wholes[s.source].add(s.target)
    closest = _without_shortcuts(wholes)
    pairs: dict[frozenset[str], Connection] = {}
    for s in sorted(found, key=lambda s: (_KINDS.index(s.kind), s)):
        pairs.setdefault(frozenset((s.source, s.target)), s)
    return [
        {"kind": s.kind, "from": s.source, "to": s.target}
        for s in pairs.values()
        if s.kind != "part_of" or s.target in closest[s.source]
    ]


def write_connections(connections: Iterable[dict[str, str]], path: Path) -> None:
    """Write one JSON object per line, sorted, so diffs stay readable."""
    ordered = sorted(connections, key=lambda c: (int(c["from"][1:]), c["kind"], int(c["to"][1:])))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for connection in ordered:
            handle.write(json.dumps(connection, sort_keys=True) + "\n")
