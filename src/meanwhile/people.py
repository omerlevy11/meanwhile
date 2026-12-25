"""Find the people who led in each event, for searching events by a person's name.

Wikidata links few leaders to single battles (Waterloo has neither Napoleon nor
Wellington), but English Wikipedia's infoboxes name the commanders. This reads which
people those fields link to, then takes each person's name, other names and notability
from Wikidata. No Wikipedia text is kept. Re-run after refreshing the events:

    python -m meanwhile fetch-people data/events.jsonl data/people.jsonl

Wikipedia limits how fast its API may be read, so a full run can take over an hour.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from itertools import batched
from typing import Any

from meanwhile.fetch import USER_AGENT, Binding, Record, run_sparql, write_snapshot

API = "https://en.wikipedia.org/w/api.php"
TITLES_PER_REQUEST = 50  # the API's maximum
TITLES_PER_QUERY = 200
PAUSE_SECONDS = 2.0

# The event types whose articles name commanders; earthquakes and treaties don't.
LED_EVENT_TYPES = frozenset(
    {
        "battle",
        "siege",
        "war",
        "military campaign",
        "military operation",
        "invasion",
        "revolution",
        "rebellion",
        "coup",
        "political crisis",
        "massacre",
        "genocide",
        "bombing",
    }
)

_NOT_SHOWN = re.compile(r"<!--.*?-->|<ref[^>]*/>|<ref.*?</ref>", re.DOTALL)
_COMMANDER_FIELD = re.compile(r"\|\s*commander\d*[a-z]?\s*=")
_BRACKETS_OR_BAR = re.compile(r"\{\{|\}\}|\[\[|\]\]|\|")
_LINK = re.compile(r"\[\[([^\[\]|#:]+)(?:\|[^\[\]]*)?\]\]")

write_people = write_snapshot
CallApi = Callable[[dict[str, str]], dict[str, Any]]


def _field_value(wikitext: str, start: int) -> str:
    """A template field's value: up to the next "|" or "}}" that isn't inside brackets."""
    depth = 0
    for token in _BRACKETS_OR_BAR.finditer(wikitext, start):
        if token[0] in ("{{", "[["):
            depth += 1
        elif depth == 0:
            return wikitext[start : token.start()]
        elif token[0] != "|":
            depth -= 1
    return wikitext[start:]


def commander_links(wikitext: str) -> list[str]:
    """Titles of the articles that an infobox's commander fields link to, in order."""
    shown = _NOT_SHOWN.sub("", wikitext)
    titles = [
        link[1].replace("_", " ").strip()
        for field in _COMMANDER_FIELD.finditer(shown)
        for link in _LINK.finditer(_field_value(shown, field.end()))
    ]
    return list(dict.fromkeys(titles))


def call_wikipedia(params: dict[str, str], retries: int = 20) -> dict[str, Any]:
    """POST to the Wikipedia API, waiting as long as it asks when it limits us."""
    body = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"}).encode()
    request = urllib.request.Request(API, data=body, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                answer: dict[str, Any] = json.load(response)
            if "error" in answer:
                raise RuntimeError(f"Wikipedia API error: {answer['error']}")
            time.sleep(PAUSE_SECONDS)
            return answer
        except urllib.error.HTTPError as error:
            if attempt == retries or (error.code != 429 and error.code < 500):
                raise
            time.sleep(int(error.headers.get("Retry-After") or 2**attempt * 5) + 1)
    raise AssertionError("unreachable")


def _pages(
    titles: Iterable[str], params: dict[str, str], call_api: CallApi
) -> Iterator[tuple[list[str], dict[str, Any]]]:
    """Each page with the asked-for titles that lead to it, following redirects."""
    for batch in batched(titles, TITLES_PER_REQUEST):
        request = {"action": "query", "redirects": "1", "titles": "|".join(batch), **params}
        more: dict[str, str] | None = {}
        while more is not None:
            answer = call_api(request | more)
            query = answer["query"]
            moved = {
                step["from"]: step["to"]
                for kind in ("normalized", "redirects")
                for step in query.get(kind, [])
            }
            asked: dict[str, list[str]] = {}
            for title in batch:
                target, hops = title, 0
                while target in moved and hops < 5:
                    target, hops = moved[target], hops + 1
                asked.setdefault(target, []).append(title)
            for page in query["pages"]:
                yield asked.get(page["title"], []), page
            more = answer.get("continue")


def _people_query(titles: Iterable[str]) -> str:
    values = " ".join(f"{json.dumps(title, ensure_ascii=False)}@en" for title in titles)
    # Some names are only kept as the label for all languages ("mul").
    return f"""SELECT ?title ?person ?name ?sitelinks
       (GROUP_CONCAT(DISTINCT ?alias; separator="|") AS ?aliases)
WHERE {{
  hint:Query hint:optimizer "None" .
  VALUES ?title {{ {values} }}
  ?article schema:name ?title ; schema:isPartOf <https://en.wikipedia.org/> ;
           schema:about ?person .
  ?person wdt:P31 wd:Q5 ; wikibase:sitelinks ?sitelinks .
  OPTIONAL {{ ?person rdfs:label ?en FILTER(LANG(?en) = "en") }}
  OPTIONAL {{ ?person rdfs:label ?mul FILTER(LANG(?mul) = "mul") }}
  BIND(COALESCE(?en, ?mul) AS ?name)
  OPTIONAL {{ ?person skos:altLabel ?alias FILTER(LANG(?alias) IN ("en", "mul")) }}
}}
GROUP BY ?title ?person ?name ?sitelinks"""


def _find_people(
    titles: Iterable[str], run_query: Callable[[str], list[Binding]]
) -> dict[str, Binding]:
    """The person each article is about; articles about anything else are left out."""
    found: dict[str, Binding] = {}
    for batch in batched(titles, TITLES_PER_QUERY):
        for row in run_query(_people_query(batch)):
            if "name" in row:
                found[row["title"]["value"]] = row
    return found


def _title(wikipedia_url: str) -> str:
    return urllib.parse.unquote(wikipedia_url.rsplit("/wiki/", 1)[1]).replace("_", " ")


def fetch_people(
    events: Iterable[Record],
    call_api: CallApi = call_wikipedia,
    run_query: Callable[[str], list[Binding]] = run_sparql,
) -> list[Record]:
    """One record per person, listing the events whose article names them a commander."""
    events_by_title: dict[str, list[str]] = {}
    for event in events:
        if event["event_type"] in LED_EVENT_TYPES and event.get("wikipedia_url"):
            events_by_title.setdefault(_title(event["wikipedia_url"]), []).append(event["qid"])

    linked: dict[str, dict[str, None]] = {}  # commander's title -> events, in order
    lead_text = {"prop": "revisions", "rvprop": "content", "rvslots": "main", "rvsection": "0"}
    for asked, page in _pages(events_by_title, lead_text, call_api):
        for revision in page.get("revisions", []):
            for commander in commander_links(revision["slots"]["main"]["content"]):
                for title in asked:
                    linked.setdefault(commander, {}).update(dict.fromkeys(events_by_title[title]))

    # Most links name the article itself. Only the rest need Wikipedia to follow a redirect.
    found = _find_people(linked, run_query)
    target_of: dict[str, str] = {}
    for asked, page in _pages([t for t in linked if t not in found], {}, call_api):
        target_of |= {title: page["title"] for title in asked if title != page["title"]}
    found |= _find_people(sorted(set(target_of.values()) - found.keys()), run_query)

    people: dict[str, Record] = {}
    events_of: dict[str, dict[str, None]] = {}
    for commander, qids in linked.items():
        row = found.get(target_of.get(commander, commander))
        if row is None:
            continue
        qid = row["person"]["value"].rsplit("/", 1)[-1]
        aliases = row["aliases"]["value"] if "aliases" in row else ""
        people[qid] = {
            "qid": qid,
            "name": row["name"]["value"],
            "aliases": sorted(filter(None, aliases.split("|"))),
            "sitelinks": int(row["sitelinks"]["value"]),
        }
        events_of.setdefault(qid, {}).update(qids)
    return [
        person | {"events": sorted(events_of[qid], key=lambda event: int(event[1:]))}
        for qid, person in people.items()
    ]
