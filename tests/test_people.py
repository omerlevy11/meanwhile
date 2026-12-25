import json
from pathlib import Path
from typing import Any

from meanwhile.people import commander_links, fetch_people, write_people

WATERLOO = """{{Infobox military conflict
| conflict = Battle of Waterloo
| combatant1 = {{flag|First French Empire}}
| commander1 = {{plainlist|
* {{flagicon|France}} '''[[Napoleon Bonaparte|Napoleon I]]'''<ref>See [[David Chandler]]</ref>
* [[Michel_Ney]] {{KIA}}
}}
| commander2 = [[Arthur Wellesley, 1st Duke of Wellington|Wellington]]<!-- [[Someone Else]] -->
| commander2a = [[File:Flag.svg|20px]] [[Rowland Hill, 1st Viscount Hill]] | strength1 = [[73,000]]
}}
The '''Battle of Waterloo''' was fought near [[Waterloo, Belgium]]."""


def test_commander_links_come_only_from_the_commander_fields() -> None:
    assert commander_links(WATERLOO) == [
        "Napoleon Bonaparte",
        "Michel Ney",
        "Arthur Wellesley, 1st Duke of Wellington",
        "Rowland Hill, 1st Viscount Hill",
    ]


def test_links_to_page_sections_are_not_people() -> None:
    assert commander_links("{{Infobox|commander1=[[Gallic War#Leaders|Eporedorix]]}}") == []


def test_article_without_commanders() -> None:
    assert commander_links("The '''1906 earthquake''' struck [[San Francisco]].") == []


def event(qid: str, title: str | None, event_type: str = "battle") -> dict[str, Any]:
    url = f"https://en.wikipedia.org/wiki/{title}" if title else None
    return {"qid": qid, "event_type": event_type, "wikipedia_url": url}


def row(title: str, qid: str, name: str | None, aliases: str = "") -> dict[str, dict[str, str]]:
    cells = {
        "title": title,
        "person": f"http://www.wikidata.org/entity/{qid}",
        "sitelinks": "289",
        "aliases": aliases,
    }
    if name:
        cells["name"] = name
    return {key: {"type": "literal", "value": value} for key, value in cells.items()}


class FakeWikis:
    """Answers the Wikipedia API and Wikidata queries from small in-memory tables."""

    def __init__(self, articles: dict[str, str], redirects: dict[str, str]) -> None:
        self.articles = articles
        self.redirects = redirects
        self.requested: list[str] = []
        self.people = {
            "Napoleon": row("Napoleon", "Q517", "Napoleon", "Bonaparte|Little Corporal"),
            "Simón Bolívar": row("Simón Bolívar", "Q8605", "Simón Bolívar"),
            "Nobody": row("Nobody", "Q9", None),
        }

    def call_api(self, params: dict[str, str]) -> dict[str, Any]:
        titles = params["titles"].split("|")
        self.requested += titles
        moved = [{"from": t, "to": self.redirects[t]} for t in titles if t in self.redirects]
        pages = []
        for title in dict.fromkeys(self.redirects.get(t, t) for t in titles):
            page: dict[str, Any] = {"title": title}
            if params.get("prop") == "revisions" and title in self.articles:
                page["revisions"] = [{"slots": {"main": {"content": self.articles[title]}}}]
            pages.append(page)
        return {"query": {"redirects": moved, "pages": pages}}

    def run_query(self, query: str) -> list[dict[str, dict[str, str]]]:
        return [found for title, found in self.people.items() if f'"{title}"@en' in query]


def test_people_are_linked_to_the_events_they_commanded_in() -> None:
    wikis = FakeWikis(
        {
            "Battle of Waterloo": "{{Infobox|commander1=[[Napoleon Bonaparte]] [[Nobody]]}}",
            "Battle of Austerlitz": "{{Infobox|commander1=[[Napoleon]] [[Grande Armée]]}}",
            "Battle of Boyacá": "{{Infobox|commander1=[[Simón Bolívar]]}}",
        },
        {"Napoleon Bonaparte": "Napoleon", "Austerlitz": "Battle of Austerlitz"},
    )
    events = [
        event("Q48314", "Battle_of_Waterloo"),
        event("Q134114", "Austerlitz"),
        event("Q613", "Battle_of_Boyac%C3%A1"),
        event("Q1", None),
        event("Q2", "1906_San_Francisco_earthquake", "earthquake"),
    ]

    people = fetch_people(events, call_api=wikis.call_api, run_query=wikis.run_query)

    assert people == [
        {
            "qid": "Q517",
            "name": "Napoleon",
            "aliases": ["Bonaparte", "Little Corporal"],
            "sitelinks": 289,
            "events": ["Q48314", "Q134114"],
        },
        {
            "qid": "Q8605",
            "name": "Simón Bolívar",
            "aliases": [],
            "sitelinks": 289,
            "events": ["Q613"],
        },
    ]
    assert "1906 San Francisco earthquake" not in wikis.requested


def test_titles_are_asked_for_in_batches_the_api_allows() -> None:
    sizes = []

    def call_api(params: dict[str, str]) -> dict[str, Any]:
        sizes.append(len(params["titles"].split("|")))
        return {"query": {"pages": []}}

    events = [event(f"Q{n}", f"Battle_{n}") for n in range(1, 121)]

    assert fetch_people(events, call_api=call_api, run_query=lambda query: []) == []
    assert sizes == [50, 50, 20]


def test_long_answers_are_continued() -> None:
    def call_api(params: dict[str, str]) -> dict[str, Any]:
        text = {"revisions": [{"slots": {"main": {"content": "{{I|commander1=[[Napoleon]]}}"}}}]}
        if "rvcontinue" in params:
            return {"query": {"pages": [{"title": "B"} | text]}}
        pages: list[dict[str, Any]] = [{"title": "A"} | text, {"title": "B"}]
        return {"continue": {"rvcontinue": "2"}, "query": {"pages": pages}}

    people = fetch_people(
        [event("Q1", "A"), event("Q2", "B")],
        call_api=call_api,
        run_query=lambda query: [row("Napoleon", "Q517", "Napoleon")],
    )

    assert people[0]["events"] == ["Q1", "Q2"]


def test_people_snapshot_is_sorted_by_id(tmp_path: Path) -> None:
    path = tmp_path / "people.jsonl"

    write_people([{"qid": "Q10", "name": "B"}, {"qid": "Q9", "name": "Á"}], path)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["qid"] for line in lines] == ["Q9", "Q10"]
    assert "Á" in lines[0]


def test_committed_snapshot_covers_the_leaders_people_will_look_for() -> None:
    path = Path(__file__).resolve().parent.parent / "data" / "people.jsonl"
    people = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    events_of = {person["qid"]: person["events"] for person in people}

    assert "Q48314" in events_of["Q517"]  # Napoleon, Waterloo
    assert "Q179670" in events_of["Q8409"]  # Alexander the Great, Gaugamela
    assert "Q179591" in events_of["Q36456"]  # Hannibal, Cannae
