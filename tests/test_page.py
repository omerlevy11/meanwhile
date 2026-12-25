import re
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


def test_search_box_is_a_combobox_with_a_list_of_suggestions(client: TestClient) -> None:
    page = client.get("/").text

    box = re.search(r'<input id="search"[^>]*>', page)
    assert box
    assert 'role="combobox"' in box.group()
    assert 'aria-autocomplete="list"' in box.group()
    assert 'aria-expanded="false"' in box.group()
    assert 'aria-controls="results"' in box.group()
    assert re.search(r'<ul id="results"[^>]*role="listbox"', page)


def test_search_can_be_narrowed_by_country_and_years(client: TestClient) -> None:
    page = client.get("/").text

    form = re.search(r'<form id="search-form".*?</form>', page, re.S)
    assert form
    for name in ("country", "from-year", "to-year"):
        assert re.search(rf'<input id="{name}"[^>]*aria-label="', form.group())
    assert "/countries" in page


def test_suggestions_say_which_person_matched(client: TestClient) -> None:
    page = client.get("/").text

    assert "matched_people" in page
    assert "events or people" in page


def test_connected_events_come_between_the_event_and_its_meanwhile(client: TestClient) -> None:
    page = client.get("/").text
    assert page.index('id="event"') < page.index('id="connections"') < page.index('id="regions"')
    assert "/connections" in page


def test_causes_and_results_show_the_sentence_that_states_them(client: TestClient) -> None:
    page = client.get("/").text
    assert "event.quote" in page
    assert 'class: "quote"' in page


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


def test_map_page(client: TestClient) -> None:
    response = client.get("/map")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<title>Map" in page
    assert 'type="range"' in page  # year slider
    assert "/map/events" in page
    assert "OpenStreetMap" in page
    assert "Wikidata" in page
    assert "innerHTML" not in page


def test_pages_share_one_stylesheet_and_link_to_each_other(client: TestClient) -> None:
    paths = ("/", "/map", "/study")

    for path in paths:
        page = client.get(path).text
        assert '<link rel="stylesheet" href="/static/site.css">' in page
        nav = re.search(r'<nav class="site-nav".*?</nav>', page, re.S)
        assert nav
        assert all(f'<a href="{other}"' in nav.group() for other in paths)
        assert f'<a href="{path}" aria-current="page">' in nav.group()
    assert client.get("/static/site.css").status_code == 200


def test_form_controls_are_big_enough_for_phones(client: TestClient) -> None:
    css = client.get("/static/site.css").text

    # iOS Safari zooms into any field set below 16px when it gets focus.
    # Apple's minimum tap target is 44 by 44 points.
    touch = re.search(r"@media \(pointer: coarse\) \{(.*?)\n\}", css, re.S)
    assert touch
    assert "font-size: max(16px, 1em)" in touch.group(1)
    assert "min-height: 44px" in touch.group(1)


@pytest.mark.parametrize("path", ["/", "/map", "/study"])
def test_pages_can_be_added_to_a_phones_home_screen(client: TestClient, path: str) -> None:
    page = client.get(path).text

    assert '<link rel="manifest" href="/static/manifest.webmanifest">' in page
    assert '<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">' in page
    assert '<link rel="icon" href="/static/icons/icon.svg" type="image/svg+xml">' in page
    assert '<meta name="apple-mobile-web-app-title" content="Meanwhile">' in page
    assert '<meta name="theme-color" content="#0e1626">' in page
    # Without viewport-fit=cover the safe-area insets around the notch are all zero.
    assert "viewport-fit=cover" in page


def test_manifest_opens_the_site_like_an_app(client: TestClient) -> None:
    response = client.get("/static/manifest.webmanifest")

    assert response.headers["content-type"].startswith("application/manifest+json")
    manifest = response.json()
    assert manifest["name"] == "Meanwhile"
    assert manifest["display"] == "standalone"
    assert (manifest["start_url"], manifest["scope"]) == ("/", "/")
    for icon in manifest["icons"]:
        assert _png_size(client, icon["src"]) == icon["sizes"]


def test_apple_touch_icon_is_an_opaque_180_pixel_square(client: TestClient) -> None:
    path = "/static/icons/apple-touch-icon.png"

    assert _png_size(client, path) == "180x180"
    # Color type 2 is RGB with no alpha: iOS paints transparent pixels black.
    assert client.get(path).content[25] == 2


def test_region_buttons_and_filters_have_a_place_on_phones(client: TestClient) -> None:
    page = client.get("/").text

    assert re.search(r'<button[^>]*id="filters-toggle"[^>]*aria-expanded="false"', page)
    assert re.search(r'<nav id="region-nav"[^>]*aria-label="', page)


def _png_size(client: TestClient, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")
    width, height = (int.from_bytes(response.content[i : i + 4], "big") for i in (16, 20))
    return f"{width}x{height}"


def test_page_explains_the_event_with_its_wikipedia_introduction(client: TestClient) -> None:
    page = client.get("/").text

    # Between the event and what else was happening, so it is read before the lists.
    assert page.index('id="event"') < page.index('id="explanation"')
    assert page.index('id="explanation"') < page.index('id="meanwhile-status"')
    assert re.search(r'<section id="explanation"[^>]*aria-label="', page)
    assert re.search(r'<button[^>]*id="explanation-more"[^>]*aria-expanded="false"', page)
    assert "https://en.wikipedia.org/w/api.php" in page


def test_page_credits_wikipedias_authors_and_license(client: TestClient) -> None:
    # The text is CC BY-SA: it needs a credit, a link to the license and a note of changes.
    page = client.get("/").text

    assert "https://creativecommons.org/licenses/by-sa/4.0/" in page
    assert "shortened" in page


def test_event_can_be_saved_to_the_study_list(client: TestClient) -> None:
    page = client.get("/").text

    assert (
        page.index('id="event-source"') < page.index('id="save"') < page.index('id="explanation"')
    )
    assert '<script src="/static/saved.js"></script>' in page
    script = client.get("/static/saved.js")
    assert script.status_code == 200
    assert "localStorage" in script.text


def test_study_page_has_the_saved_list_and_a_quiz(client: TestClient) -> None:
    response = client.get("/study")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    page = response.text
    assert "<title>Study" in page
    assert 'id="saved"' in page
    assert 'id="quiz"' in page
    assert "/quiz?" in page
    assert '<script src="/static/saved.js"></script>' in page
    assert "innerHTML" not in page + client.get("/static/saved.js").text


def test_study_page_says_the_list_stays_in_this_browser(client: TestClient) -> None:
    assert "only in this browser" in client.get("/study").text


def test_study_page_credits_its_sources(client: TestClient) -> None:
    page = client.get("/study").text

    assert "Wikidata" in page
    assert "CC0" in page
    assert "https://creativecommons.org/licenses/by-sa/4.0/" in page
