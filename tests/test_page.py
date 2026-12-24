from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from tests.factories import api_client, record


@pytest.fixture
def client(conn: psycopg.Connection, tmp_path: Path) -> Iterator[TestClient]:
    with api_client(conn, tmp_path, [record()]) as test_client:
        yield test_client


def test_home_page_is_the_meanwhile_page(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<title>Meanwhile" in page
    assert 'id="search"' in page
    assert "/meanwhile" in page  # the page calls the Meanwhile endpoint


def test_page_never_injects_data_as_html(client: TestClient) -> None:
    # Labels come from Wikidata; the page must only ever set them as text.
    assert "innerHTML" not in client.get("/").text


def test_page_credits_the_data_source(client: TestClient) -> None:
    page = client.get("/").text

    assert "Wikidata" in page
    assert "CC0" in page


def test_page_draws_a_map_with_bundled_leaflet(client: TestClient) -> None:
    page = client.get("/").text

    assert "/static/vendor/leaflet/leaflet.js" in page
    assert 'id="map"' in page
    assert "OpenStreetMap" in page  # tile attribution
    script = client.get("/static/vendor/leaflet/leaflet.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]


def test_page_supports_dark_mode(client: TestClient) -> None:
    assert '<meta name="color-scheme" content="dark">' in client.get("/").text
