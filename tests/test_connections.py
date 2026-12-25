import json
import re
from pathlib import Path
from typing import Any

import pytest

from meanwhile.connections import fetch_connections, write_connections
from tests.factories import record


def event(qid: str, start: int, end: int | None = None) -> dict[str, Any]:
    def year(value: int) -> dict[str, Any]:
        return {"time": f"{value:04d}-01-01T00:00:00Z", "precision": 9, "calendar": None}

    return record(qid=qid, start=year(start), end=year(end) if end else None)


WAR = event("Q1", 1803, 1815)
CAMPAIGN = event("Q2", 1815, 1815)
BATTLE = event("Q3", 1815)
LATER = event("Q4", 1820)


FRANCE = "Q142"


def connect(events: list[dict[str, Any]], *statements: tuple[str, str, str]) -> list[Any]:
    """Fetch from a stand-in for Wikidata that holds just these statements.

    It leaves France out only when the query leaves countries out.
    """

    def fake_run(query: str) -> list[dict[str, Any]]:
        items = set(re.findall(r"wd:(Q\d+)", query))
        properties = set(re.findall(r"wdt:(P\d+)", query))
        uri = "http://www.wikidata.org/entity/"
        return [
            {
                "e": {"type": "uri", "value": uri + e},
                "p": {"type": "uri", "value": "http://www.wikidata.org/prop/direct/" + p},
                "other": {"type": "uri", "value": uri + other},
            }
            for e, p, other in statements
            if e in items and p in properties
            if not (other == FRANCE and "FILTER NOT EXISTS" in query and "wd:Q6256" in query)
        ]

    return [(c["kind"], c["from"], c["to"]) for c in fetch_connections(events, fake_run)]


@pytest.mark.parametrize(
    ("prop", "expected"),
    [
        ("P361", ("part_of", "Q3", "Q2")),
        ("P1542", ("cause", "Q3", "Q2")),
        ("P1536", ("cause", "Q3", "Q2")),
        ("P1537", ("cause", "Q3", "Q2")),
        ("P156", ("precedes", "Q3", "Q2")),
        ("P527", ("part_of", "Q2", "Q3")),
        ("P828", ("cause", "Q2", "Q3")),
        ("P1478", ("cause", "Q2", "Q3")),
        ("P1479", ("cause", "Q2", "Q3")),
        ("P155", ("precedes", "Q2", "Q3")),
    ],
)
def test_each_property_gives_a_kind_and_a_direction(
    prop: str, expected: tuple[str, str, str]
) -> None:
    assert connect([CAMPAIGN, BATTLE], ("Q3", prop, "Q2")) == [expected]


def test_the_same_connection_stated_from_both_sides_is_kept_once() -> None:
    assert connect([CAMPAIGN, BATTLE], ("Q3", "P361", "Q2"), ("Q2", "P527", "Q3")) == [
        ("part_of", "Q3", "Q2")
    ]


def test_connections_to_unknown_events_and_to_itself_are_dropped() -> None:
    assert connect([BATTLE], ("Q3", "P156", "Q99"), ("Q3", "P156", "Q3")) == []


def test_part_of_reaches_through_an_item_that_is_not_in_the_data() -> None:
    statements = [("Q3", "P361", "Q98"), ("Q98", "P361", "Q99"), ("Q99", "P361", "Q1")]
    assert connect([WAR, BATTLE], *statements) == [("part_of", "Q3", "Q1")]


def test_part_of_does_not_reach_through_a_country() -> None:
    # A border of France isn't a part of the treaties that France is a part of.
    statements = [("Q3", "P361", "Q98"), ("Q98", "P361", FRANCE), ("Q1", "P527", FRANCE)]
    assert connect([WAR, BATTLE], *statements) == []


def test_only_the_closest_whole_is_kept() -> None:
    statements = [("Q3", "P361", "Q1"), ("Q3", "P361", "Q2"), ("Q2", "P361", "Q1")]
    assert connect([WAR, CAMPAIGN, BATTLE], *statements) == [
        ("part_of", "Q2", "Q1"),
        ("part_of", "Q3", "Q2"),
    ]


@pytest.mark.parametrize(
    "statement",
    [
        ("Q4", "P361", "Q1"),  # an 1820 battle of a war that ended in 1815
        ("Q4", "P1542", "Q3"),  # caused something five years earlier
        ("Q4", "P156", "Q3"),  # came before something five years earlier
    ],
)
def test_connections_that_the_dates_contradict_are_dropped(statement: tuple[str, str, str]) -> None:
    assert connect([WAR, BATTLE, LATER], statement) == []


def test_an_event_with_no_known_end_can_have_later_parts() -> None:
    ongoing = event("Q5", 1803)
    assert connect([ongoing, LATER], ("Q4", "P361", "Q5")) == [("part_of", "Q4", "Q5")]


def test_connections_stated_in_both_directions_are_dropped() -> None:
    assert connect([CAMPAIGN, BATTLE], ("Q3", "P156", "Q2"), ("Q2", "P156", "Q3")) == []


def test_two_events_have_one_kind_of_connection() -> None:
    statements = [("Q3", "P155", "Q2"), ("Q3", "P828", "Q2"), ("Q3", "P361", "Q2")]
    assert connect([CAMPAIGN, BATTLE], *statements) == [("part_of", "Q3", "Q2")]
    assert connect([CAMPAIGN, BATTLE], *statements[:2]) == [("cause", "Q2", "Q3")]


def test_events_that_cannot_be_dated_have_no_connections() -> None:
    backwards = event("Q6", 1815, 1700)
    assert connect([backwards, BATTLE], ("Q3", "P361", "Q6")) == []


def test_file_is_sorted_jsonl(tmp_path: Path) -> None:
    target = tmp_path / "connections.jsonl"
    write_connections(
        [
            {"kind": "part_of", "from": "Q10", "to": "Q1"},
            {"kind": "cause", "from": "Q9", "to": "Q1"},
        ],
        target,
    )
    lines = target.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["from"] for line in lines] == ["Q9", "Q10"]
    assert lines[0] == '{"from": "Q9", "kind": "cause", "to": "Q1"}'
