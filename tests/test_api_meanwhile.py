from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from tests.factories import api_client, record


def event(
    qid: str, year: int, continents: list[str], sitelinks: int, **extra: Any
) -> dict[str, Any]:
    time = f"{year:+05d}-01-01T00:00:00Z".lstrip("+")
    return record(
        qid=qid,
        label=f"Event {qid}",
        sitelinks=sitelinks,
        start={"time": time, "precision": 9, "calendar": None},
        continents=continents,
        **extra,
    )


RECORDS = [
    record(),  # Battle of Cannae: 216 BCE (year -215), Europe
    event("Q10", -215, ["Europe"], 90),  # same region as Cannae: not "elsewhere"
    event("Q11", -215, ["Asia"], 50),
    event("Q12", -215, ["Asia"], 70),
    event("Q13", -215, ["Asia"], 10),
    event("Q14", -210, ["Africa"], 20),  # 5 years later
    event("Q15", -215, ["Africa", "Europe"], 30),  # partly in Europe: not "elsewhere"
    event("Q16", -215, ["Asia", "Africa"], 5),  # listed under both regions
    event("Q17", -215, [], 99, coordinates=None),  # place unknown
    event("Q18", -300, ["Asia"], 99),  # far outside the period
    event("Q19", 1850, ["Asia"], 1),
    record(
        qid="Q20",
        label="Long drought",
        sitelinks=1,
        start={"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": None},
        continents=["Europe"],
    ),  # 19th century: 1801-1900
    event("Q21", 1801, ["Africa"], 3),
    event("Q22", -215, [], 1, coordinates=None),  # no region of its own
]


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS) as test_client:
        yield test_client


def groups(client: TestClient, qid: str, **params: Any) -> dict[str, list[str]]:
    response = client.get(f"/events/{qid}/meanwhile", params=params)
    assert response.status_code == 200, response.text
    return {g["region"]: [e["id"] for e in g["events"]] for g in response.json()["regions"]}


def test_same_year_events_elsewhere_grouped_by_region_most_notable_first(
    client: TestClient,
) -> None:
    assert groups(client, "Q179591", years=0) == {
        "Africa": ["Q16"],
        "Asia": ["Q12", "Q11", "Q13", "Q16"],
    }


def test_response_names_the_event_and_the_period(client: TestClient) -> None:
    body = client.get("/events/Q179591/meanwhile", params={"years": 5}).json()

    assert body["event"] == client.get("/events/Q179591").json()
    assert body["period"] == {"from_year": -220, "to_year": -210}
    assert [g["region"] for g in body["regions"]] == ["Africa", "Asia"]


def test_default_period_is_ten_years_either_side(client: TestClient) -> None:
    body = client.get("/events/Q179591/meanwhile").json()

    assert body["period"] == {"from_year": -225, "to_year": -205}
    assert groups(client, "Q179591")["Africa"] == ["Q14", "Q16"]


def test_per_region_limits_each_group(client: TestClient) -> None:
    assert groups(client, "Q179591", years=0, per_region=1) == {
        "Africa": ["Q16"],
        "Asia": ["Q12"],
    }


def test_six_events_per_region_by_default(conn: psycopg.Connection, tmp_path: Path) -> None:
    others = [event(f"Q{n}", -215, ["Asia"], n) for n in range(1, 9)]
    with api_client(conn, tmp_path, [record(), *others]) as client:
        assert groups(client, "Q179591") == {"Asia": ["Q8", "Q7", "Q6", "Q5", "Q4", "Q3"]}


def test_event_across_most_of_the_world_is_compared_with_every_region(
    conn: psycopg.Connection, tmp_path: Path
) -> None:
    # Leaving out its own regions would leave World War II with nothing to show.
    records = [
        event("Q362", 1940, ["Africa", "Asia", "Europe"], 293, coordinates=None),
        event("Q3", 1940, ["Africa", "Asia", "Europe"], 1),  # one place, in a wide country
        event("Q1", 1940, ["Europe"], 5),
        event("Q2", 1940, ["Oceania"], 5),
    ]
    with api_client(conn, tmp_path, records) as client:
        result = groups(client, "Q362")
        assert result["Europe"] == ["Q1", "Q3"]
        assert result["Oceania"] == ["Q2"]
        assert groups(client, "Q3") == {"Oceania": ["Q2"]}


def test_imprecise_event_uses_its_whole_range(client: TestClient) -> None:
    body = client.get("/events/Q20/meanwhile", params={"years": 0}).json()

    assert body["period"] == {"from_year": 1801, "to_year": 1900}
    assert groups(client, "Q20", years=0) == {"Africa": ["Q21"], "Asia": ["Q19"]}


def test_event_without_region_compares_against_every_region(client: TestClient) -> None:
    result = groups(client, "Q22", years=0)

    assert result["Europe"] == ["Q10", "Q179591", "Q15"]
    assert "Q17" not in sum(result.values(), [])  # no region: can't place it anywhere


def test_nothing_elsewhere_returns_no_groups(client: TestClient) -> None:
    body = client.get("/events/Q18/meanwhile", params={"years": 0}).json()

    assert body["regions"] == []


def test_unknown_event_is_404(client: TestClient) -> None:
    response = client.get("/events/Q999/meanwhile")

    assert response.status_code == 404
    assert response.json() == {"detail": "event not found"}


@pytest.mark.parametrize(
    "path,params",
    [
        ("/events/179591/meanwhile", {}),
        ("/events/Q179591/meanwhile", {"years": -1}),
        ("/events/Q179591/meanwhile", {"years": 101}),
        ("/events/Q179591/meanwhile", {"per_region": 0}),
        ("/events/Q179591/meanwhile", {"per_region": 11}),
    ],
)
def test_invalid_requests_are_rejected(
    client: TestClient, path: str, params: dict[str, Any]
) -> None:
    assert client.get(path, params=params).status_code == 422
