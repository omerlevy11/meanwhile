from pathlib import Path

import psycopg
import pytest

from meanwhile.__main__ import main
from tests.conftest import TEST_DATABASE_URL
from tests.factories import person, write_jsonl


def reset() -> None:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute(
            "DROP TABLE IF EXISTS"
            " event_people, people, event_connections, events, schema_migrations"
        )
        conn.execute("DROP TYPE IF EXISTS date_precision, calendar_model")


def test_migrate_command_applies_and_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    reset()

    try:
        assert main(["migrate"]) == 0

        with psycopg.connect(TEST_DATABASE_URL) as conn:
            rows = conn.execute("SELECT name FROM schema_migrations ORDER BY name").fetchall()
        assert [name for (name,) in rows] == [
            "001_create_events.sql",
            "002_event_places_and_notability.sql",
            "003_search_indexes.sql",
            "004_map_index.sql",
            "005_search_text.sql",
            "006_typo_distance.sql",
            "007_event_aliases.sql",
            "008_people.sql",
            "009_event_connections.sql",
            "010_connection_quotes.sql",
        ]
    finally:
        reset()


def test_unknown_command_fails() -> None:
    with pytest.raises(SystemExit):
        main(["explode"])


def test_fetch_command_writes_snapshot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import meanwhile.__main__ as cli

    monkeypatch.setattr(
        cli,
        "fetch_all",
        lambda event_types: [{"qid": "Q179591", "label": "Battle of Cannae"}],
    )
    monkeypatch.setattr(cli, "fetch_aliases", lambda records: records[0].update(aliases=["X"]))
    target = tmp_path / "events.jsonl"

    assert main(["fetch", str(target)]) == 0

    assert target.read_text(encoding="utf-8") == (
        '{"aliases": ["X"], "label": "Battle of Cannae", "qid": "Q179591"}\n'
    )


def test_fetch_connections_command_reads_events_and_writes_connections(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import meanwhile.__main__ as cli

    monkeypatch.setattr(
        cli,
        "fetch_connections",
        lambda events: [{"kind": "cause", "from": event["qid"], "to": "Q2"} for event in events],
    )
    events, target = tmp_path / "events.jsonl", tmp_path / "connections.jsonl"
    events.write_text('{"qid": "Q1"}\n', encoding="utf-8")

    assert main(["fetch-connections", str(events), str(target)]) == 0

    assert target.read_text(encoding="utf-8") == '{"from": "Q1", "kind": "cause", "to": "Q2"}\n'


def test_fetch_people_command_reads_events_and_writes_people(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import meanwhile.__main__ as cli

    monkeypatch.setattr(
        cli,
        "fetch_people",
        lambda events: [{"qid": "Q517", "events": [event["qid"] for event in events]}],
    )
    events, target = tmp_path / "events.jsonl", tmp_path / "people.jsonl"
    events.write_text('{"qid": "Q48314"}\n', encoding="utf-8")

    assert main(["fetch-people", str(events), str(target)]) == 0

    assert target.read_text(encoding="utf-8") == '{"events": ["Q48314"], "qid": "Q517"}\n'


def test_import_command_migrates_and_loads_snapshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    snapshot = tmp_path / "events.jsonl"
    snapshot.write_text(
        '{"qid": "Q179591", "label": "Battle of Cannae", "event_type": "battle", '
        '"start": {"time": "-0215-07-29T00:00:00Z", "precision": 11, "calendar": null}}\n'
        '{"qid": "Q185736", "label": "Second Punic War", "event_type": "war", '
        '"start": {"time": "-0217-01-01T00:00:00Z", "precision": 9, "calendar": null}}\n',
        encoding="utf-8",
    )
    people = write_jsonl(tmp_path / "people.jsonl", [person()])
    causes = write_jsonl(
        tmp_path / "causes.jsonl",
        [{"cause": "Q185736", "effect": "Q179591", "article": "Hannibal", "quote": "It did."}],
    )
    connections = tmp_path / "connections.jsonl"
    connections.write_text(
        '{"from": "Q179591", "kind": "part_of", "to": "Q185736"}\n', encoding="utf-8"
    )
    reset()

    try:
        assert main(["import", str(snapshot)]) == 0
        options = ["--people", str(people), "--connections", str(connections)]
        options += ["--causes", str(causes)]
        assert main(["import", str(snapshot), *options]) == 0

        with psycopg.connect(TEST_DATABASE_URL) as conn:
            rows = conn.execute("SELECT wikidata_id, start_year FROM events ORDER BY 1").fetchall()
            led = conn.execute("SELECT event_id, person_id FROM event_people").fetchall()
            links = conn.execute(
                "SELECT kind, from_event, to_event FROM event_connections ORDER BY kind"
            ).fetchall()
        assert rows == [("Q179591", -215), ("Q185736", -217)]
        assert led == [("Q179591", "Q36456")]
        assert links == [("cause", "Q185736", "Q179591"), ("part_of", "Q179591", "Q185736")]
    finally:
        reset()
