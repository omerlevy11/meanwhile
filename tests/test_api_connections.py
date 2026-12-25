import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.importer import import_causes, import_connections
from tests.factories import api_client, record, write_jsonl


def event(qid: str, start: str, end: str | None = None, **extra: Any) -> dict[str, Any]:
    def day(text: str) -> dict[str, Any]:
        return {"time": f"{text}T00:00:00Z", "precision": 11, "calendar": None}

    fields = {
        "label": f"Event {qid}",
        "sitelinks": 50,
        "start": day(start),
        "end": day(end) if end else None,
    }
    return record(qid=qid, **(fields | extra))


RECORDS = [
    event("Q1", "1803-05-18", "1815-11-20"),  # war
    event("Q2", "1815-03-20", "1815-07-08"),  # campaign in the war
    event("Q3", "1815-06-18"),  # battle in the campaign
    event("Q4", "1815-06-16", sitelinks=5),
    event("Q5", "1815-06-10", sitelinks=90),
    event("Q6", "1815-06-01", sitelinks=80),
    event("Q7", "1815-07-02", sitelinks=70),
    event("Q8", "1815-06-18"),  # the same day: neither before nor after
    record(
        qid="Q9",
        label="Event Q9",
        sitelinks=50,
        start={"time": "1815-01-01T00:00:00Z", "precision": 9, "calendar": None},
    ),  # some day in 1815: the order is unknown
    event("Q10", "1814-01-01"),  # cause
    event("Q11", "1816-01-01"),  # result
    event("Q12", "1813-01-01"),
    event("Q13", "1817-01-01"),
    event("Q14", "1815-06-17", label=None),
    event("Q15", "1900-01-01"),  # connected to nothing
]
CONNECTIONS = [
    ("part_of", "Q2", "Q1"),
    *[("part_of", f"Q{n}", "Q2") for n in (3, 4, 5, 6, 7, 8, 9, 14)],
    ("cause", "Q10", "Q3"),
    ("cause", "Q3", "Q11"),
    ("precedes", "Q12", "Q3"),
    ("precedes", "Q3", "Q13"),
    ("precedes", "Q3", "Q999"),  # not in the database
]


def write(path: Path, connections: list[tuple[str, str, str]]) -> Path:
    lines = [json.dumps({"kind": k, "from": a, "to": b}) + "\n" for k, a, b in connections]
    path.write_text("".join(lines), encoding="utf-8")
    return path


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS) as test_client:
        import_connections(conn, write(tmp_path / "connections.jsonl", CONNECTIONS))
        yield test_client


def connections(client: TestClient, qid: str, **params: Any) -> dict[str, Any]:
    response = client.get(f"/events/{qid}/connections", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def ids(events: list[dict[str, Any]]) -> list[str]:
    return [event["id"] for event in events]


def test_causes_results_and_what_came_before_and_after(client: TestClient) -> None:
    body = connections(client, "Q3")
    assert ids(body["causes"]) == ["Q10"]
    assert ids(body["results"]) == ["Q11"]
    assert ids(body["before"]) == ["Q12"]
    assert ids(body["after"]) == ["Q13"]


def test_part_of_goes_up_to_the_widest_event_closest_first(client: TestClient) -> None:
    assert ids(connections(client, "Q3")["part_of"]) == ["Q2", "Q1"]


def test_neighbors_are_the_closest_in_time_within_the_same_event(client: TestClient) -> None:
    """Without the event of the same day, the one with no known day, or the unnamed one."""
    neighbors = connections(client, "Q3")["neighbors"]
    assert neighbors["within"]["id"] == "Q2"
    assert ids(neighbors["before"]) == ["Q5", "Q4"]
    assert ids(neighbors["after"]) == ["Q7"]


def test_an_event_with_no_known_day_has_no_neighbors(client: TestClient) -> None:
    assert connections(client, "Q9")["neighbors"] is None


def test_parts_are_the_most_notable_in_order_of_time(client: TestClient) -> None:
    body = connections(client, "Q2", parts=2)
    assert ids(body["parts"]) == ["Q6", "Q5"]
    assert body["parts_total"] == 7  # without the unnamed one
    everything = connections(client, "Q2", parts=100)
    assert ids(everything["parts"]) == ["Q9", "Q6", "Q5", "Q4", "Q3", "Q8", "Q7"]


def test_an_event_with_no_connections_has_empty_lists(client: TestClient) -> None:
    assert connections(client, "Q15") == {
        "part_of": [],
        "causes": [],
        "results": [],
        "before": [],
        "after": [],
        "neighbors": None,
        "parts": [],
        "parts_total": 0,
    }


def test_unknown_event_is_404_and_bad_input_422(client: TestClient) -> None:
    assert client.get("/events/Q999/connections").status_code == 404
    assert client.get("/events/nope/connections").status_code == 422
    assert client.get("/events/Q3/connections?parts=0").status_code == 422


def test_a_circle_of_parts_ends(
    client: TestClient, conn: psycopg.Connection, tmp_path: Path
) -> None:
    circle = [("part_of", "Q1", "Q2"), ("part_of", "Q2", "Q3"), ("part_of", "Q3", "Q1")]
    import_connections(conn, write(tmp_path / "circle.jsonl", circle))
    assert sorted(ids(connections(client, "Q1")["part_of"])) == ["Q2", "Q3"]


def test_import_replaces_what_was_there(
    client: TestClient, conn: psycopg.Connection, tmp_path: Path
) -> None:
    path = write(tmp_path / "new.jsonl", [("cause", "Q3", "Q7"), ("cause", "Q3", "Q999")])
    assert import_connections(conn, path) == 1
    body = connections(client, "Q3")
    assert ids(body["results"]) == ["Q7"]
    assert body["part_of"] == body["causes"] == []


def test_import_names_the_malformed_line(conn: psycopg.Connection, tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('\n{"kind": "cause"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        import_connections(conn, path)


QUOTE = {
    "cause": "Q10",
    "effect": "Q3",
    "article": "Event Q3",
    "quote": "The march led to the battle.",
}


def test_a_cause_carries_the_sentence_that_states_it(
    client: TestClient, conn: psycopg.Connection, tmp_path: Path
) -> None:
    stated = [QUOTE, QUOTE | {"cause": "Q3", "effect": "Q8", "article": "Was it? A/B"}]
    assert import_causes(conn, write_jsonl(tmp_path / "causes.jsonl", stated)) == 2

    body = connections(client, "Q3")
    assert ids(body["causes"]) == ["Q10"]  # Wikidata has this one too
    assert body["causes"][0]["quote"] == {
        "text": "The march led to the battle.",
        "article": "Event Q3",
        "url": "https://en.wikipedia.org/wiki/Event_Q3",
    }
    assert {event["id"]: event["quote"] and event["quote"]["url"] for event in body["results"]} == {
        "Q8": "https://en.wikipedia.org/wiki/Was_it%3F_A/B",
        "Q11": None,  # only on Wikidata
    }
    assert ids(connections(client, "Q8")["causes"]) == ["Q3"]


def test_a_stated_cause_is_not_also_listed_as_before(
    client: TestClient, conn: psycopg.Connection, tmp_path: Path
) -> None:
    stated = [QUOTE | {"cause": "Q12"}, QUOTE | {"cause": "Q999"}]
    assert import_causes(conn, write_jsonl(tmp_path / "causes.jsonl", stated)) == 1

    body = connections(client, "Q3")
    assert ids(body["causes"]) == ["Q12", "Q10"]
    assert body["before"] == []


def test_import_of_causes_names_the_malformed_line(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    path = write_jsonl(tmp_path / "causes.jsonl", [{"cause": "Q1", "effect": "Q2"}])
    with pytest.raises(ValueError, match="line 1"):
        import_causes(conn, path)
