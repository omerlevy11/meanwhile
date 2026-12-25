from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from tests.factories import api_client, person, record


def on(date: str) -> dict[str, Any]:
    return {"time": f"{date}T00:00:00Z", "precision": 11, "calendar": None}


RECORDS = [
    record(qid="Q1", label="Battle of Waterloo", sitelinks=120, start=on("1815-06-18")),
    record(qid="Q2", label="Battle of Austerlitz", sitelinks=90, start=on("1805-12-02")),
    record(qid="Q3", label="Napoleon's crossing", sitelinks=2, start=on("1800-05-15")),
    record(qid="Q4", label="Annapoleonis riot", sitelinks=99, start=on("1700-01-01")),
    record(qid="Q5", label=None, sitelinks=1, start=on("1796-05-10")),
]
NAPOLEON = person(
    qid="Q517",
    name="Napoleon",
    aliases=["Napoleone Bonaparte", "100% Emperor"],
    sitelinks=289,
    events=["Q1", "Q2", "Q5"],
)
WELLINGTON = person(
    qid="Q131691",
    name="Arthur Wellesley, 1st Duke of Wellington",
    aliases=[],
    sitelinks=100,
    events=["Q1"],
)
JEROME = person(
    qid="Q7721", name="Jérôme Bonaparte", aliases=["Hieronymus"], sitelinks=60, events=["Q1"]
)


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS, [NAPOLEON, WELLINGTON, JEROME]) as test_client:
        yield test_client


def found(client: TestClient, **params: Any) -> dict[str, list[str]]:
    response = client.get("/events", params=params)
    assert response.status_code == 200, response.text
    return {event["id"]: event["matched_people"] for event in response.json()["events"]}


def test_a_name_finds_the_events_the_person_led_in(client: TestClient) -> None:
    assert found(client, q="wellesley") == {"Q1": ["Arthur Wellesley, 1st Duke of Wellington"]}
    assert found(client, q="jerome") == {"Q1": ["Jérôme Bonaparte"]}


def test_other_names_work_after_the_name_people_are_known_by(client: TestClient) -> None:
    assert found(client, q="bonaparte") == {
        "Q1": ["Jérôme Bonaparte", "Napoleon"],
        "Q2": ["Napoleon"],
        "Q5": ["Napoleon"],
    }


def test_events_of_people_known_by_the_name_come_before_other_names(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Normandy landings", sitelinks=150),
        record(qid="Q2", label="Battle of Trafalgar", sitelinks=80),
    ]
    people = [
        person(qid="Q11", name="Omar Bradley", aliases=["Omar Nelson Bradley"], events=["Q1"]),
        person(qid="Q12", name="Horatio Nelson", aliases=[], sitelinks=1, events=["Q2"]),
    ]
    with api_client(conn, tmp_path, records, people) as client:
        assert list(found(client, q="nelson")) == ["Q2", "Q1"]


def test_a_full_name_beats_words_split_between_person_and_event(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Great Northern War", sitelinks=99),
        record(qid="Q2", label="Battle of Gaugamela", sitelinks=90),
    ]
    people = [
        person(qid="Q11", name="Alexander Menshikov", aliases=["the Prince"], events=["Q1"]),
        person(qid="Q12", name="Alexander the Great", aliases=[], events=["Q2"]),
    ]
    with api_client(conn, tmp_path, records, people) as client:
        assert list(found(client, q="alexander the great")) == ["Q2", "Q1"]


def test_another_name_typed_in_full_counts_like_the_persons_own(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Hundred Days", sitelinks=99),
        record(qid="Q2", label="Battle of Leuthen", sitelinks=50),
    ]
    scattered = ["Frederick, the eldest prince of Great Britain"]
    people = [
        person(qid="Q11", name="George IV", aliases=scattered, events=["Q1"]),
        person(qid="Q12", name="Frederick II", aliases=["Frederick the Great"], events=["Q2"]),
    ]
    with api_client(conn, tmp_path, records, people) as client:
        assert list(found(client, q="frederick  the great")) == ["Q2", "Q1"]


def test_event_names_come_before_people_only_partly_called_that(client: TestClient) -> None:
    assert list(found(client, q="napoleo")) == ["Q3", "Q1", "Q2", "Q5", "Q4"]


def test_a_person_called_exactly_that_comes_before_namesakes(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Crimean War", sitelinks=150),
        record(qid="Q2", label="Napoleonic Wars", sitelinks=120),
        record(qid="Q3", label="Battle of Waterloo", sitelinks=90),
    ]
    people = [
        person(qid="Q11", name="Napoleon III", aliases=[], events=["Q1"]),
        person(qid="Q12", name="Napoleon", aliases=[], events=["Q2", "Q3"]),
    ]
    with api_client(conn, tmp_path, records, people) as client:
        assert found(client, q="napoleon") == {
            "Q2": ["Napoleon"],
            "Q3": ["Napoleon"],
            "Q1": ["Napoleon III"],
        }
        assert list(found(client, q="napoleon")) == ["Q2", "Q3", "Q1"]


def test_short_words_of_a_persons_name_do_not_favor_events_containing_them(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    records = [
        record(qid="Q1", label="Battle of Gaugamela", sitelinks=90),
        record(qid="Q2", label="Battle of the Granicus", sitelinks=50),
    ]
    alexander = person(name="Alexander the Great", events=["Q1", "Q2"])
    with api_client(conn, tmp_path, records, [alexander]) as client:
        assert list(found(client, q="alexander the great")) == ["Q1", "Q2"]


def test_a_person_called_exactly_that_ranks_with_event_names(client: TestClient) -> None:
    assert list(found(client, q="napoleon")) == ["Q1", "Q2", "Q3", "Q5", "Q4"]
    assert found(client, q="napoleon")["Q3"] == []


def test_a_person_can_be_combined_with_an_event_name_or_year(client: TestClient) -> None:
    assert found(client, q="napoleon austerlitz") == {"Q2": ["Napoleon"]}
    assert found(client, q="napoleon 1815") == {"Q1": ["Napoleon"]}
    assert found(client, q="napoleon", to_year=1799) == {"Q5": ["Napoleon"], "Q4": []}


def test_the_words_must_belong_to_one_person(client: TestClient) -> None:
    assert found(client, q="arthur bonaparte") == {}
    assert found(client, q="arthur wellington") == {
        "Q1": ["Arthur Wellesley, 1st Duke of Wellington"]
    }


def test_the_words_must_belong_to_one_of_the_persons_names(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    george = person(
        name="George III of Great Britain",
        aliases=["George William Frederick", "George the Third"],
        events=["Q1"],
    )
    with api_client(conn, tmp_path, RECORDS, [george]) as client:
        assert found(client, q="frederick the great") == {}
        assert list(found(client, q="william frederick")) == ["Q1"]
        assert list(found(client, q="great frederick waterloo")) == []


def test_a_name_must_match_from_the_start_of_a_word(client: TestClient) -> None:
    assert found(client, q="ellesley") == {}


def test_pattern_characters_in_a_name_are_literal(client: TestClient) -> None:
    assert found(client, q="100%") == {
        "Q1": ["Napoleon"],
        "Q2": ["Napoleon"],
        "Q5": ["Napoleon"],
    }
    assert found(client, q="n.poleon") == {}


def test_a_year_alone_names_no_people(client: TestClient) -> None:
    assert found(client, q="1815") == {"Q1": []}


def test_an_event_matched_by_its_own_name_names_no_people(client: TestClient) -> None:
    assert found(client, q="waterloo") == {"Q1": []}


def test_pages_do_not_repeat_or_skip_events(client: TestClient) -> None:
    pages = [found(client, q="napoleon", limit=2, offset=offset) for offset in (0, 2, 4)]

    assert [list(page) for page in pages] == [["Q1", "Q2"], ["Q3", "Q5"], ["Q4"]]
