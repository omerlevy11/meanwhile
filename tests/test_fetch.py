import json
from pathlib import Path
from typing import Any

import pytest

from meanwhile.fetch import (
    EVENT_TYPES,
    EventType,
    build_query,
    fetch_all,
    merge_bindings,
    write_snapshot,
)

GREGORIAN = "http://www.wikidata.org/entity/Q1985727"
JULIAN = "http://www.wikidata.org/entity/Q1985786"


def uri(value: str) -> dict[str, str]:
    return {"type": "uri", "value": value}


def lit(value: str) -> dict[str, str]:
    return {"type": "literal", "value": value}


def entity(qid: str) -> dict[str, str]:
    return uri(f"http://www.wikidata.org/entity/{qid}")


CANNAE_ROWS: list[dict[str, Any]] = [
    {
        "e": entity("Q179591"),
        "eLabel": lit("Battle of Cannae"),
        "eDescription": lit("battle of the Second Punic War"),
        "sitelinks": lit("80"),
        "pitTime": lit("-0215-07-29T00:00:00Z"),
        "pitPrec": lit("11"),
        "pitCal": uri(JULIAN),
        "coord": lit("Point(16.1325 41.306388888)"),
        "countryLabel": lit("Italy"),
        "continentLabel": lit("Europe"),
        "article": uri("https://en.wikipedia.org/wiki/Battle_of_Cannae"),
    },
    {
        "e": entity("Q179591"),
        "eLabel": lit("Battle of Cannae"),
        "eDescription": lit("battle of the Second Punic War"),
        "sitelinks": lit("80"),
        "pitTime": lit("-0215-07-29T00:00:00Z"),
        "pitPrec": lit("11"),
        "pitCal": uri(JULIAN),
        "coord": lit("Point(16.1325 41.306388888)"),
        "countryLabel": lit("Ancient Rome"),
        "article": uri("https://en.wikipedia.org/wiki/Battle_of_Cannae"),
    },
]

BATTLE = EventType(name="battle", qid="Q178561", limit=5000)


def test_query_targets_type_page_and_order() -> None:
    query = build_query(BATTLE, offset=2500, page_size=2500)

    assert "wdt:P31 wd:Q178561" in query
    assert "ORDER BY DESC(?sitelinks) ?e" in query
    assert "LIMIT 2500" in query
    assert "OFFSET 2500" in query
    assert "wikibase:DeprecatedRank" in query


def test_event_types_are_unique_and_within_target_size() -> None:
    qids = [event_type.qid for event_type in EVENT_TYPES]
    assert len(qids) == len(set(qids))
    assert 5_000 <= sum(event_type.limit for event_type in EVENT_TYPES) <= 20_000


def test_rows_for_one_item_merge_into_one_record() -> None:
    records = merge_bindings(CANNAE_ROWS, "battle")

    assert records == [
        {
            "qid": "Q179591",
            "label": "Battle of Cannae",
            "description": "battle of the Second Punic War",
            "event_type": "battle",
            "sitelinks": 80,
            "start": {"time": "-0215-07-29T00:00:00Z", "precision": 11, "calendar": JULIAN},
            "end": None,
            "coordinates": {"lon": 16.1325, "lat": 41.306388888},
            "countries": ["Ancient Rome", "Italy"],
            "continents": ["Europe"],
            "wikipedia_url": "https://en.wikipedia.org/wiki/Battle_of_Cannae",
        }
    ]


def test_start_and_end_used_when_no_point_in_time() -> None:
    rows = [
        {
            "e": entity("Q132568"),
            "eLabel": lit("Battle of the Somme"),
            "sitelinks": lit("70"),
            "startTime": lit("1916-07-01T00:00:00Z"),
            "startPrec": lit("11"),
            "startCal": uri(GREGORIAN),
            "endTime": lit("1916-11-17T00:00:00Z"),
            "endPrec": lit("11"),
            "endCal": uri(GREGORIAN),
            "locCoord": lit("Point(1.4976 50.2197)"),
        }
    ]

    [record] = merge_bindings(rows, "battle")

    assert record["start"]["time"] == "1916-07-01T00:00:00Z"
    assert record["end"] == {"time": "1916-11-17T00:00:00Z", "precision": 11, "calendar": GREGORIAN}
    # No coordinates of its own: fall back to its location's coordinates.
    assert record["coordinates"] == {"lon": 1.4976, "lat": 50.2197}
    assert record["description"] is None
    assert record["countries"] == []
    assert record["wikipedia_url"] is None


def test_most_precise_then_earliest_date_wins() -> None:
    rows = [
        {**CANNAE_ROWS[0], "pitTime": lit("-0215-01-01T00:00:00Z"), "pitPrec": lit("9")},
        {**CANNAE_ROWS[0], "pitTime": lit("-0215-08-02T00:00:00Z"), "pitPrec": lit("11")},
        CANNAE_ROWS[0],
    ]

    [record] = merge_bindings(rows, "battle")

    assert record["start"]["time"] == "-0215-07-29T00:00:00Z"


def test_item_without_any_date_is_dropped() -> None:
    rows = [{"e": entity("Q1"), "eLabel": lit("Undated"), "sitelinks": lit("3")}]

    assert merge_bindings(rows, "battle") == []


def test_fetch_all_pages_until_short_page() -> None:
    calls: list[str] = []
    pages = [CANNAE_ROWS, []]

    def fake_run(query: str) -> list[dict[str, Any]]:
        calls.append(query)
        return pages[len(calls) - 1]

    small = EventType(name="battle", qid="Q178561", limit=4)
    records = fetch_all([small], run_query=fake_run, page_size=2)

    assert [record["qid"] for record in records] == ["Q179591"]
    assert len(calls) == 2
    assert "OFFSET 0" in calls[0] and "OFFSET 2" in calls[1]


def test_item_in_two_types_is_kept_once() -> None:
    def fake_run(query: str) -> list[dict[str, Any]]:
        return CANNAE_ROWS[:1]

    types = [
        EventType(name="battle", qid="Q178561", limit=1),
        EventType(name="massacre", qid="Q3199915", limit=1),
    ]

    records = fetch_all(types, run_query=fake_run, page_size=1)

    assert len(records) == 1
    assert records[0]["event_type"] == "battle"


def test_snapshot_is_sorted_jsonl(tmp_path: Path) -> None:
    target = tmp_path / "events.jsonl"
    records = merge_bindings(CANNAE_ROWS, "battle")
    other = {**records[0], "qid": "Q100"}

    write_snapshot([records[0], other], target)

    lines = target.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["qid"] for line in lines] == ["Q100", "Q179591"]


@pytest.mark.parametrize("text", ["Point(1 2 3)", "LINESTRING(1 2, 3 4)", "nonsense"])
def test_unparseable_coordinates_become_none(text: str) -> None:
    rows = [{**CANNAE_ROWS[0], "coord": lit(text)}]

    [record] = merge_bindings(rows, "battle")

    assert record["coordinates"] is None


def test_label_equal_to_qid_means_no_label() -> None:
    rows = [{**CANNAE_ROWS[0], "eLabel": lit("Q179591")}]

    [record] = merge_bindings(rows, "battle")

    assert record["label"] is None
