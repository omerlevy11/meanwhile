import io
import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from meanwhile.fetch import (
    EVENT_TYPES,
    FAMOUS_EVENTS,
    SKIPPED_ITEMS,
    EventType,
    build_query,
    fetch_aliases,
    fetch_all,
    fetch_world_war_countries,
    merge_bindings,
    run_sparql,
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
    # Names that are the same in every language are filed under "mul", not "en".
    assert 'wikibase:language "en,mul"' in query


def test_event_types_are_unique_and_within_target_size() -> None:
    keys = [(event_type.qid, event_type.subclasses) for event_type in EVENT_TYPES]
    assert len(keys) == len(set(keys))
    assert 5_000 <= sum(t.limit for t in EVENT_TYPES if not t.min_sitelinks) <= 20_000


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
            "loc": entity("Q3230"),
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


def test_query_can_include_subclasses_above_a_notability_floor() -> None:
    # World War II is a "world war", a subclass of "war", so an exact type match misses it.
    war = EventType(name="war", qid="Q198", limit=1000, subclasses=True, min_sitelinks=20)

    query = build_query(war, offset=0, page_size=1000)

    assert "wdt:P31/wdt:P279* wd:Q198" in query
    assert "FILTER(?sitelinks >= 20)" in query
    assert "SELECT DISTINCT ?e ?sitelinks" in query


def test_exact_type_query_has_no_floor() -> None:
    query = build_query(BATTLE, offset=0, page_size=10)

    assert "P279" not in query
    assert ">=" not in query


def test_start_and_end_win_over_a_point_in_time_for_lasting_events() -> None:
    # World War I also has "point in time: 11 November 1918" on Wikidata.
    rows = [
        {
            "e": entity("Q361"),
            "eLabel": lit("World War I"),
            "pitTime": lit("1918-11-11T00:00:00Z"),
            "pitPrec": lit("11"),
            "startTime": lit("1914-07-28T00:00:00Z"),
            "startPrec": lit("11"),
            "endTime": lit("1918-11-11T00:00:00Z"),
            "endPrec": lit("11"),
        }
    ]

    [record] = merge_bindings(rows, "war", lasting=True)

    assert record["start"]["time"] == "1914-07-28T00:00:00Z"
    assert record["end"]["time"] == "1918-11-11T00:00:00Z"

    # A treaty's range is how long it was in force; the point is when it was signed.
    [record] = merge_bindings(rows, "treaty")

    assert record["start"]["time"] == "1918-11-11T00:00:00Z"
    assert record["end"] is None


def war_rows(country: str, *places: tuple[str, str, str]) -> list[dict[str, Any]]:
    """One row per (location QID, coordinates, continent)."""
    return [
        {
            "e": entity("Q362"),
            "eLabel": lit("World War II"),
            "pitTime": lit("1939-09-01T00:00:00Z"),
            "pitPrec": lit("11"),
            "countryLabel": lit(country),
            "continentLabel": lit("Asia"),
            "loc": entity(qid),
            "locCoord": lit(point),
            "locContinentLabel": lit(continent),
        }
        for qid, point, continent in places
    ]


def test_continents_come_from_locations_too() -> None:
    rows = war_rows("Japan", ("Q46", "Point(9 49)", "Europe"), ("Q15", "Point(17 2)", "Africa"))

    [record] = merge_bindings(rows, "war")

    assert record["continents"] == ["Africa", "Asia", "Europe"]


def test_countries_that_miss_most_of_the_continents_are_dropped() -> None:
    # Wikidata's only country for World War II is Japan. "Japan" would be a wrong answer.
    rows = war_rows("Japan", ("Q46", "Point(9 49)", "Europe"), ("Q15", "Point(17 2)", "Africa"))

    [record] = merge_bindings(rows, "war")

    assert record["countries"] == []


def test_countries_that_miss_one_continent_are_kept() -> None:
    # The Battle of Romani was in Egypt (Africa on Wikidata), on Sinai (Asia).
    rows = war_rows("Egypt", ("Q36678", "Point(33 29)", "Africa"))

    [record] = merge_bindings(rows, "battle")

    assert record["countries"] == ["Egypt"]


def test_a_location_on_several_continents_does_not_drop_countries() -> None:
    # The Middle East counts as Asia, Africa and Europe, which says nothing against Iran.
    rows = war_rows(
        "Iran", ("Q7204", "Point(41 29)", "Africa"), ("Q7204", "Point(41 29)", "Europe")
    )

    [record] = merge_bindings(rows, "war")

    assert record["countries"] == ["Iran"]
    assert record["continents"] == ["Asia"]

    for row in rows:  # with no country, the vague location is all there is
        del row["countryLabel"], row["continentLabel"]
    [record] = merge_bindings(rows, "war")
    assert record["continents"] == ["Africa", "Europe"]


def test_several_locations_give_no_single_point() -> None:
    rows = war_rows("Japan", ("Q46", "Point(9 49)", "Europe"), ("Q15", "Point(17 2)", "Africa"))

    [record] = merge_bindings(rows, "war")

    assert record["coordinates"] is None


def test_fetch_aliases_adds_sorted_alternative_names() -> None:
    queries: list[str] = []

    def fake_run(query: str) -> list[dict[str, Any]]:
        queries.append(query)
        if "wd:Q362" not in query:
            return []
        return [
            {"e": entity("Q362"), "alias": lit("WW2")},
            {"e": entity("Q362"), "alias": lit("Second World War")},
        ]

    records: list[dict[str, Any]] = [{"qid": "Q362"}, {"qid": "Q1"}, {"qid": "Q2"}]
    fetch_aliases(records, run_query=fake_run, batch_size=2)

    assert len(queries) == 2
    assert records[0]["aliases"] == ["Second World War", "WW2"]
    assert records[1]["aliases"] == records[2]["aliases"] == []


def test_a_place_in_eurasia_is_not_in_north_america() -> None:
    # The Russian Empire is "Eurasia, North America" (Alaska) on Wikidata. Eurasia names no
    # region, but keeping the rest would put Napoleon's invasion of Russia in North America.
    base = {
        "e": entity("Q179250"),
        "eLabel": lit("French invasion of Russia"),
        "pitTime": lit("1812-06-24T00:00:00Z"),
        "pitPrec": lit("11"),
        "countryLabel": lit("Russian Empire"),
        "loc": entity("Q34266"),
    }
    rows = [
        {**base, "continentLabel": lit(name), "locContinentLabel": lit(name)}
        for name in ("Eurasia", "North America")
    ]

    [record] = merge_bindings(rows, "war")

    assert record["continents"] == ["Eurasia"]
    assert record["countries"] == ["Russian Empire"]

    # A location on two regions still says more than "Eurasia".
    rows = [{**rows[0], "locContinentLabel": lit(name)} for name in ("Asia", "Europe")]
    [record] = merge_bindings(rows, "war")
    assert record["continents"] == ["Asia", "Eurasia", "Europe"]


def test_a_response_cut_off_by_a_server_timeout_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    # The service answers 200 and starts streaming, then ends the JSON with a Java stack trace.
    answers = [b'{"results": {"bindings": [ {"e":', b'{"results": {"bindings": []}}']
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_, **__: io.BytesIO(answers.pop(0)))
    monkeypatch.setattr("meanwhile.fetch.time.sleep", lambda _: None)

    assert run_sparql("SELECT 1") == []
    assert answers == []


def test_query_can_name_its_items() -> None:
    famous = EventType("era", limit=2, items=("Q4692", "Q2269"))

    query = build_query(famous, offset=0, page_size=1000)

    assert "VALUES ?e { wd:Q4692 wd:Q2269 }" in query
    assert "?e wdt:P31" not in query  # whatever their type on Wikidata


def test_dates_can_come_from_other_properties() -> None:
    # Apollo 11 has a launch date and no point in time.
    launch = EventType("space mission", limit=1, items=("Q43653",), point="P619")

    query = build_query(launch, offset=0, page_size=1000)

    assert "?e p:P619 ?pitSt" in query
    assert "wdt:P619|wdt:P580" in query
    assert "P585" not in query


def test_famous_events_are_listed_once() -> None:
    items = [qid for famous in FAMOUS_EVENTS for qid in famous.items]

    assert len(items) == len(set(items))
    assert all(famous.limit == len(famous.items) for famous in FAMOUS_EVENTS)


def test_world_wars_get_the_countries_their_battles_were_in() -> None:
    queries: list[str] = []

    def fake_run(query: str) -> list[dict[str, Any]]:
        queries.append(query)
        return [
            {"war": entity("Q361"), "countryLabel": lit("France")},
            {"war": entity("Q361"), "countryLabel": lit("Belgium")},
            {"war": entity("Q362"), "countryLabel": lit("Poland")},
        ]

    records: list[dict[str, Any]] = [
        {"qid": "Q361", "countries": []},
        {"qid": "Q362", "countries": ["Japan"]},
        {"qid": "Q1", "countries": ["Italy"]},
    ]
    fetch_world_war_countries(records, run_query=fake_run)

    assert len(queries) == 1
    assert "wdt:P361+ ?war" in queries[0]
    assert [record["countries"] for record in records] == [
        ["Belgium", "France"],
        ["Poland"],
        ["Italy"],
    ]


def test_narrower_types_of_treaty_are_dated_by_their_signing() -> None:
    # The Treaty of Trianon is a "peace treaty". A treaty's start and end say when it was in force.
    [treaties] = [t for t in EVENT_TYPES if t.qid == "Q131569" and t.subclasses]

    assert treaties.name == "treaty"
    assert treaties.min_sitelinks == 20
    assert not treaties.lasting


def test_items_with_misleading_dates_are_skipped() -> None:
    qid = next(iter(SKIPPED_ITEMS))
    rows = [CANNAE_ROWS[0], {**CANNAE_ROWS[0], "e": entity(qid)}]

    records = fetch_all([EventType("battle", "Q178561", 1)], run_query=lambda _: rows, page_size=1)

    assert [record["qid"] for record in records] == ["Q179591"]
