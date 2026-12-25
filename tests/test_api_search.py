from collections.abc import Iterator
from pathlib import Path
from typing import Any, get_args

import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.app import Region
from meanwhile.importer import REGIONS
from tests.factories import JULIAN, api_client, record

RECORDS = [
    record(),  # Battle of Cannae, 216 BCE, Europe, sitelinks 80
    record(
        qid="Q361",
        label="World War I",
        sitelinks=250,
        start={"time": "1914-07-28T00:00:00Z", "precision": 11, "calendar": None},
        end={"time": "1918-11-11T00:00:00Z", "precision": 11, "calendar": None},
        countries=["France", "Germany"],
        continents=["Europe", "Asia"],
    ),
    record(
        qid="Q3",
        label="Long drought",
        sitelinks=5,
        start={"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": None},
        coordinates=None,
        countries=["India"],
        continents=["Asia"],
    ),
    record(
        qid="Q4",
        label="100% literal battle",
        sitelinks=1,
        start={"time": "-0545-01-01T00:00:00Z", "precision": 9, "calendar": JULIAN},
        coordinates=None,
        countries=[],
        continents=[],
    ),
    record(qid="Q5", label=None, sitelinks=0, countries=[], continents=[]),
]


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS) as test_client:
        yield test_client


def ids(client: TestClient, **params: Any) -> list[str]:
    response = client.get("/events", params=params)
    assert response.status_code == 200, response.text
    return [event["id"] for event in response.json()["events"]]


def test_no_filters_returns_all_events_most_notable_first(client: TestClient) -> None:
    assert ids(client) == ["Q361", "Q179591", "Q3", "Q4", "Q5"]


def test_results_use_the_event_shape(client: TestClient) -> None:
    body = client.get("/events", params={"q": "cannae"}).json()

    assert body["next_offset"] is None
    assert body["events"] == [client.get("/events/Q179591").json() | {"matched_people": []}]


def test_text_search_is_case_insensitive_substring_of_label(client: TestClient) -> None:
    assert ids(client, q="CANNAE") == ["Q179591"]
    assert ids(client, q="battle") == ["Q179591", "Q4"]


def test_text_search_treats_like_wildcards_literally(client: TestClient) -> None:
    assert ids(client, q="0%") == ["Q4"]
    assert ids(client, q="_") == []
    assert ids(client, q="\\") == []


def test_text_matches_words_in_any_order(client: TestClient) -> None:
    assert ids(client, q="cannae battle") == ["Q179591"]
    assert ids(client, q="  battle   cannae ") == ["Q179591"]


def test_text_needs_every_word(client: TestClient) -> None:
    assert ids(client, q="cannae drought") == []


def test_text_finds_alternative_names(conn: psycopg.Connection, tmp_path: Path) -> None:
    records = [
        record(qid="Q362", label="World War II", aliases=["Second World War", "WW2"]),
        record(qid="Q1", label="Battle of Midway"),  # a snapshot without aliases still loads
        record(qid="Q2", label=None, aliases=["Große Hungersnot"]),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q="ww2") == ["Q362"]
        assert ids(client, q="second world war") == ["Q362"]
        assert ids(client, q="world war") == ["Q362"]
        assert ids(client, q="midway") == ["Q1"]
        assert ids(client, q="grosse") == ["Q2"]


@pytest.mark.parametrize("text", ["wwi", "world war 1", "world war i", "WW1"])
def test_short_words_that_match_whole_come_first(
    conn: psycopg.Connection, tmp_path: Path, text: str
) -> None:
    # "wwi" also starts "WWII", and "1" starts "1939".
    records = [
        record(
            qid="Q362",
            label="World War II",
            aliases=["WWII", "World War 2, 1939–1945", "WW1939"],
            sitelinks=293,
        ),
        record(qid="Q361", label="World War I", aliases=["WWI", "World War 1", "WW1"]),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q=text) == ["Q361", "Q362"]


def test_blank_text_is_no_filter(client: TestClient) -> None:
    assert ids(client, q="  ") == ids(client)


def test_text_ignores_accents_and_dash_style(conn: psycopg.Connection, tmp_path: Path) -> None:
    records = [
        record(qid="Q1", label="Battle of Maipú"),
        record(qid="Q2", label="Heligoland–Zanzibar Treaty"),
        record(qid="Q3", label="Siege of Acre"),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q="maipu") == ["Q1"]
        assert ids(client, q="MAIPÚ") == ["Q1"]
        assert ids(client, q="ácre") == ["Q3"]
        assert ids(client, q="heligoland-zanzibar") == ["Q2"]


def test_matches_at_the_start_of_a_word_come_first(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Nanjing Massacre", sitelinks=90),
        record(qid="Q2", label="Siege of Acre", sitelinks=30),
        record(qid="Q3", label="Fall of Acre", sitelinks=40),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q="acre") == ["Q3", "Q2", "Q1"]


@pytest.mark.parametrize("text", ["(", "[a", "*", "a+", "（", "＼"])
def test_text_with_pattern_characters_is_harmless(client: TestClient, text: str) -> None:
    assert ids(client, q=text) == []


def test_wildcards_stay_literal_after_normalizing(client: TestClient) -> None:
    assert ids(client, q="％") == ["Q4"]  # a fullwidth percent sign, normalized to "%"


@pytest.mark.parametrize(
    "text",
    [
        "cannae 216 bce",
        "Cannae, 216 BCE",
        "cannae 216 B.C.",
        "216bc cannae",
        "216 bce battle",
    ],
)
def test_text_may_include_a_bce_year(client: TestClient, text: str) -> None:
    assert ids(client, q=text) == ["Q179591"]


def test_text_may_include_a_year(client: TestClient) -> None:
    assert ids(client, q="war 1916") == ["Q361"]
    assert ids(client, q="war 1916 ad") == ["Q361"]
    assert ids(client, q="war 1950") == []
    assert ids(client, q="cannae 215 bce") == []


def test_a_year_alone_finds_what_happened_then(client: TestClient) -> None:
    assert ids(client, q="1916") == ["Q361"]
    assert ids(client, q="1870") == ["Q3"]  # "19th century"


def test_events_dated_to_the_year_come_before_wider_ranges(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    century = {"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": None}
    exact = {"time": "1815-06-18T00:00:00Z", "precision": 11, "calendar": None}
    records = [
        record(qid="Q1", label="Long drought", sitelinks=90, start=century),
        record(qid="Q2", label="Battle of Waterloo", sitelinks=50, start=exact),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q="1815") == ["Q2", "Q1"]


def test_a_number_in_the_name_still_matches(client: TestClient) -> None:
    assert ids(client, q="100%") == ["Q4"]
    assert ids(client, q="100") == ["Q4"]


@pytest.mark.parametrize("text", ["canae", "cannea", "batle cannae", "canae 216 bce"])
def test_a_typo_finds_the_closest_names(client: TestClient, text: str) -> None:
    body = client.get("/events", params={"q": text}).json()

    assert [e["id"] for e in body["events"]] == ["Q179591"]
    assert body["approximate"] is True
    assert body["next_offset"] is None


def test_the_closest_name_comes_first(conn: psycopg.Connection, tmp_path: Path) -> None:
    records = [
        record(qid="Q1", label="Battle of Verden", sitelinks=90),
        record(qid="Q2", label="Battle of Verdun", sitelinks=50),
    ]
    with api_client(conn, tmp_path, records) as client:
        assert ids(client, q="verdum") == ["Q2", "Q1"]


def test_exact_matches_are_not_mixed_with_similar_names(client: TestClient) -> None:
    body = client.get("/events", params={"q": "cannae"}).json()

    assert [e["id"] for e in body["events"]] == ["Q179591"]
    assert body["approximate"] is False


def test_typos_respect_the_other_filters(client: TestClient) -> None:
    assert ids(client, q="canae", region="Asia") == []
    assert ids(client, q="canae 1815") == []


def test_unrelated_or_short_words_have_no_similar_names(client: TestClient) -> None:
    assert ids(client, q="pizza") == []
    assert ids(client, q="wxr") == []
    assert ids(client, q="x" * 200) == []


def test_paging_past_the_last_match_does_not_fall_back_to_similar_names(
    client: TestClient,
) -> None:
    body = client.get("/events", params={"q": "cannae", "offset": 5}).json()

    assert body == {"events": [], "next_offset": None, "approximate": False}


def test_period_returns_events_overlapping_it(client: TestClient) -> None:
    assert ids(client, from_year=1901, to_year=1920) == ["Q361"]
    assert ids(client, from_year=1918, to_year=1950) == ["Q361"]


def test_period_uses_astronomical_years_for_bce(client: TestClient) -> None:
    # -215 is 216 BCE (year 0 is 1 BCE).
    assert ids(client, from_year=-215, to_year=-215) == ["Q179591", "Q5"]
    assert ids(client, from_year=-214, to_year=0) == []


def test_imprecise_date_matches_anywhere_in_its_range(client: TestClient) -> None:
    # "19th century" (precision 7) spans 1801-1900.
    assert ids(client, from_year=1801, to_year=1801) == ["Q3"]
    assert ids(client, from_year=1900, to_year=1900) == ["Q3"]
    assert "Q3" not in ids(client, to_year=1800)


def test_period_may_be_open_on_either_side(client: TestClient) -> None:
    assert ids(client, from_year=1901) == ["Q361"]
    assert ids(client, to_year=-500) == ["Q4"]


def test_period_ending_before_it_starts_is_rejected(client: TestClient) -> None:
    response = client.get("/events", params={"from_year": 1920, "to_year": 1900})

    assert response.status_code == 422
    assert "from_year" in response.text


def test_region_filter(client: TestClient) -> None:
    assert ids(client, region="Asia") == ["Q361", "Q3"]


def test_unknown_region_is_rejected(client: TestClient) -> None:
    assert client.get("/events", params={"region": "Atlantis"}).status_code == 422


def test_country_filter_matches_any_listed_country(client: TestClient) -> None:
    assert ids(client, country="Italy") == ["Q179591"]
    assert ids(client, country="Ancient Rome") == ["Q179591"]
    assert ids(client, country="ital") == []


def test_events_without_location_or_place_are_still_found(client: TestClient) -> None:
    assert ids(client, q="drought") == ["Q3"]
    assert ids(client, to_year=-500) == ["Q4"]


def test_filters_combine(client: TestClient) -> None:
    assert ids(client, q="battle", region="Europe", from_year=-300, to_year=-100) == ["Q179591"]


def test_pagination(client: TestClient) -> None:
    first = client.get("/events", params={"limit": 2}).json()
    second = client.get("/events", params={"limit": 2, "offset": 2}).json()
    last = client.get("/events", params={"limit": 2, "offset": 4}).json()

    assert [e["id"] for e in first["events"]] == ["Q361", "Q179591"]
    assert first["next_offset"] == 2
    assert [e["id"] for e in second["events"]] == ["Q3", "Q4"]
    assert second["next_offset"] == 4
    assert [e["id"] for e in last["events"]] == ["Q5"]
    assert last["next_offset"] is None


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"q": ""},
        {"q": "x" * 201},
        {"from_year": "216 BCE"},
        {"q": "a\x00b"},
        {"country": "\x00"},
        {"offset": 10**20},
    ],
)
def test_invalid_parameters_are_rejected(client: TestClient, params: dict[str, Any]) -> None:
    assert client.get("/events", params=params).status_code == 422


def test_region_choices_match_the_imported_regions() -> None:
    assert get_args(Region) == REGIONS
