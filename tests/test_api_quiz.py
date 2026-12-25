import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.importer import import_causes, import_connections
from tests.factories import api_client, record, write_jsonl


def event(qid: str, year: int, **extra: Any) -> dict[str, Any]:
    start = {"time": f"{year:04}-01-01T00:00:00Z", "precision": 9, "calendar": None}
    return record(**({"qid": qid, "label": f"Event {qid}", "start": start} | extra))


RECORDS = [
    event("Q1", 1800),  # causes the war
    event("Q2", 1810),  # the war
    event("Q3", 1820),  # a result of the war
    event("Q4", 1821),  # another result
    *[event(f"Q{n}", 1770 + n) for n in range(10, 15)],  # before the war
    *[event(f"Q{n}", 1810 + n) for n in range(20, 25)],  # after the war
    event("Q30", 1900, label=None),
    event("Q31", 1810, label="Same year as the war"),
    event("Q32", 1790, label="Event Q10"),  # another event of the same name
    event("Q40", 1900, label="Battle of Guam"),
    *[event(f"Q{n}", 1861 + n, label="Battle of guam") for n in range(41, 46)],  # 1902 to 1906
    event("Q50", 1825, label="Civil War"),
    event("Q51", 1830, label="Civil War"),  # a result of the other one
]
QUOTE = "Event Q1 led to Event Q2."


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS) as test_client:
        links = [("Q2", "Q3"), ("Q2", "Q4"), ("Q50", "Q51")]
        connections = [{"kind": "cause", "from": a, "to": b} for a, b in links]
        import_connections(conn, write_jsonl(tmp_path / "connections.jsonl", connections))
        cause = {"cause": "Q1", "effect": "Q2", "article": "Event Q2", "quote": QUOTE}
        import_causes(conn, write_jsonl(tmp_path / "causes.jsonl", [cause]))
        yield test_client


def quiz(client: TestClient, *ids: str, **params: Any) -> list[dict[str, Any]]:
    response = client.get("/quiz", params={"event": list(ids), **params})
    assert response.status_code == 200, response.text
    questions = response.json()["questions"]
    assert isinstance(questions, list)
    return questions


def by_kind(questions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {question["kind"]: question for question in questions}


def test_event_is_asked_about_its_date_a_cause_and_a_result(client: TestClient) -> None:
    questions = quiz(client, "Q2")

    assert sorted(question["kind"] for question in questions) == ["cause", "date", "result"]
    assert {question["event"]["id"] for question in questions} == {"Q2"}


def test_date_comes_first_because_the_other_answers_show_it(client: TestClient) -> None:
    for _ in range(10):
        assert quiz(client, "Q2")[0]["kind"] == "date"


def test_right_cause_comes_with_its_quote(client: TestClient) -> None:
    question = by_kind(quiz(client, "Q2"))["cause"]

    right = question["options"][question["answer"]]
    assert right["event"]["id"] == "Q1"
    assert right["text"] == "Event Q1"
    assert question["quote"]["text"] == QUOTE


def test_wrong_causes_all_came_after_the_event(client: TestClient) -> None:
    # Nothing that began after an event can have caused it, so a wrong option is surely wrong.
    for _ in range(10):
        question = by_kind(quiz(client, "Q2"))["cause"]
        wrong = [o for i, o in enumerate(question["options"]) if i != question["answer"]]
        assert len(wrong) == 3
        assert all(option["event"]["date"]["earliest_year"] > 1810 for option in wrong)


def test_wrong_results_all_came_before_the_event(client: TestClient) -> None:
    for _ in range(10):
        question = by_kind(quiz(client, "Q2"))["result"]
        right = question["options"][question["answer"]]
        wrong = [o for i, o in enumerate(question["options"]) if i != question["answer"]]
        assert right["event"]["id"] in {"Q3", "Q4"}
        assert len(wrong) == 3
        assert all(option["event"]["date"]["latest_year"] < 1810 for option in wrong)


def test_options_have_different_names(client: TestClient) -> None:
    for _ in range(30):
        for question in quiz(client, "Q2"):
            names = [option["text"] for option in question["options"]]
            assert len(set(names)) == 4


def test_dates_of_events_of_the_same_name_are_not_wrong_options(client: TestClient) -> None:
    for _ in range(20):
        for question in quiz(client, "Q40"):
            options = {option["text"] for option in question["options"]}
            assert not options & {str(year) for year in range(1902, 1907)}


def test_result_of_the_same_name_is_not_asked_for(client: TestClient) -> None:
    assert [question["kind"] for question in quiz(client, "Q50")] == ["date"]


def test_every_event_is_asked_about_before_any_is_asked_about_twice(client: TestClient) -> None:
    ids = ["Q2", "Q3", "Q10", "Q11"]
    for _ in range(10):
        questions = quiz(client, *ids, limit=4)
        assert {question["event"]["id"] for question in questions} == set(ids)


def test_unknown_and_unnamed_events_are_left_out(client: TestClient) -> None:
    assert quiz(client, "Q999", "Q30") == []
    assert {q["event"]["id"] for q in quiz(client, "Q999", "Q30", "Q10")} == {"Q10"}


def test_repeated_event_counts_once(client: TestClient) -> None:
    assert len(quiz(client, "Q10", "Q10")) == 1


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"event": ["nonsense"]},
        {"event": ["Q1"], "limit": 0},
        {"event": [f"Q{n}" for n in range(1, 102)]},
    ],
)
def test_bad_requests_are_rejected(client: TestClient, params: dict[str, Any]) -> None:
    assert client.get("/quiz", params=params).status_code == 422


def test_quiz_is_never_cached(client: TestClient) -> None:
    response = client.get("/quiz", params={"event": "Q2"})
    assert response.headers["cache-control"] == "no-store"
    assert json.loads(response.text)["questions"]
