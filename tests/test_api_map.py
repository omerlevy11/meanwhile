from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from meanwhile.queries import _longitude_boxes
from tests.factories import api_client, record


def at(qid: str, lon: float, lat: float, year: int, sitelinks: int, **extra: Any) -> dict[str, Any]:
    time = f"{year:+05d}-01-01T00:00:00Z".lstrip("+")
    return record(
        qid=qid,
        label=f"Event {qid}",
        sitelinks=sitelinks,
        start={"time": time, "precision": 9, "calendar": None},
        coordinates={"lon": lon, "lat": lat},
        **extra,
    )


RECORDS = [
    record(),  # Battle of Cannae: lon 16.13, lat 41.31, 216 BCE, sitelinks 80
    at("Q10", 2.35, 48.85, 1815, 50),  # Paris
    at("Q11", -0.12, 51.5, 1815, 70),  # London
    at("Q12", 139.7, 35.7, 1815, 30),  # Tokyo
    at("Q13", -157.8, 21.3, 1815, 20),  # Honolulu
    at("Q14", 2.35, 48.85, 1900, 10),  # Paris, later
    record(qid="Q15", label="Somewhere", coordinates=None),  # no location
    record(
        qid="Q16",
        label="Long drought",
        sitelinks=5,
        start={"time": "1850-01-01T00:00:00Z", "precision": 7, "calendar": None},
        coordinates={"lon": 2.0, "lat": 48.0},
    ),  # 19th century: 1801-1900
]

EUROPE = {"west": -10, "south": 35, "east": 30, "north": 60}


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, RECORDS) as test_client:
        yield test_client


def ids(client: TestClient, **params: Any) -> list[str]:
    response = client.get("/map/events", params=params)
    assert response.status_code == 200, response.text
    return [f["properties"]["id"] for f in response.json()["features"]]


def test_returns_geojson_points_in_the_area_most_notable_first(client: TestClient) -> None:
    response = client.get("/map/events", params={**EUROPE, "from_year": 1815, "to_year": 1815})
    body = response.json()

    assert response.headers["content-type"].startswith("application/geo+json")
    assert body["type"] == "FeatureCollection"
    assert body["truncated"] is False
    assert [f["properties"]["id"] for f in body["features"]] == ["Q11", "Q10", "Q16"]
    london = body["features"][0]
    assert london["type"] == "Feature"
    assert london["geometry"] == {"type": "Point", "coordinates": [-0.12, 51.5]}
    assert london["properties"] == {
        "id": "Q11",
        "label": "Event Q11",
        "event_type": "battle",
        "date": "1815",
        "earliest_year": 1815,
        "latest_year": 1815,
    }


def test_year_range_uses_possible_years(client: TestClient) -> None:
    # The 19th-century drought (1801-1900) matches 1900 but not 1901.
    assert ids(client, **EUROPE, from_year=1900, to_year=1900) == ["Q14", "Q16"]
    assert ids(client, **EUROPE, from_year=1901, to_year=2000) == []


def test_bce_years(client: TestClient) -> None:
    assert ids(client, **EUROPE, from_year=-220, to_year=-210) == ["Q179591"]


def test_area_crossing_the_antimeridian(client: TestClient) -> None:
    pacific = {"west": 120, "south": 0, "east": -150, "north": 50}
    assert ids(client, **pacific, from_year=1800, to_year=1900) == ["Q12", "Q13"]


@pytest.mark.parametrize(
    "west,east",
    [
        (120, 210),  # raw Leaflet bounds after panning east across the antimeridian
        (-240, -150),  # the same area, panned west
    ],
)
def test_longitudes_beyond_180_wrap(client: TestClient, west: float, east: float) -> None:
    area = {"west": west, "south": 0, "east": east, "north": 50}
    assert ids(client, **area, from_year=1800, to_year=1900) == ["Q12", "Q13"]


def test_view_wider_than_the_world_covers_everything(client: TestClient) -> None:
    area = {"west": -250, "south": -90, "east": 250, "north": 90}
    assert ids(client, **area, from_year=1815, to_year=1815) == ["Q11", "Q10", "Q12", "Q13", "Q16"]


def test_events_without_location_are_never_mapped(client: TestClient) -> None:
    world = {"west": -180, "south": -90, "east": 180, "north": 90}
    assert "Q15" not in ids(client, **world, from_year=-1000, to_year=2000)


def test_limit_marks_truncated(client: TestClient) -> None:
    body = client.get(
        "/map/events", params={**EUROPE, "from_year": 1800, "to_year": 1900, "limit": 2}
    ).json()

    assert [f["properties"]["id"] for f in body["features"]] == ["Q11", "Q10"]
    assert body["truncated"] is True


@pytest.mark.parametrize(
    "params",
    [
        {**EUROPE, "from_year": 1900, "to_year": 1800},
        {**EUROPE, "south": 70, "from_year": 1800, "to_year": 1900},
        {**EUROPE, "north": 91, "from_year": 1800, "to_year": 1900},
        {**EUROPE, "west": "inf", "from_year": 1800, "to_year": 1900},
        {**EUROPE, "east": 2_000_000, "from_year": 1800, "to_year": 1900},
        {**EUROPE, "from_year": 1800, "to_year": 1900, "limit": 0},
        {**EUROPE, "from_year": 1800, "to_year": 1900, "limit": 2001},
        {"west": 0, "south": 0, "east": 10, "from_year": 1800, "to_year": 1900},
        {**EUROPE, "from_year": 1800},
    ],
)
def test_invalid_requests_are_rejected(client: TestClient, params: dict[str, Any]) -> None:
    assert client.get("/map/events", params=params).status_code == 422


@pytest.mark.parametrize(
    "west,east,boxes",
    [
        (-10, 30, (-10, 30, -10, 30)),
        (120, -150, (120, 180, -180, -150)),
        (170, 200, (170, 180, -180, -160)),
        (-180, 180, (-180, 180, -180, 180)),
        (-170, 190, (-180, 180, -180, 180)),  # exactly 360: the world
        (5, 5, (5, 5, 5, 5)),  # zero width stays zero width
    ],
)
def test_longitude_boxes(west: float, east: float, boxes: tuple[float, ...]) -> None:
    assert _longitude_boxes(west, east) == boxes
