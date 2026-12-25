"""Command line entry point: python -m meanwhile <command>."""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

from meanwhile.connections import fetch_connections, write_connections
from meanwhile.db import migrate
from meanwhile.fetch import (
    EVENT_TYPES,
    FAMOUS_EVENTS,
    fetch_aliases,
    fetch_all,
    fetch_world_war_countries,
    write_snapshot,
)
from meanwhile.importer import (
    import_causes,
    import_connections,
    import_people,
    import_snapshot,
)
from meanwhile.people import fetch_people, write_people


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meanwhile")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    fetch = commands.add_parser("fetch", help="download events from Wikidata into a snapshot")
    fetch.add_argument("output", type=Path, help="JSONL file to write, e.g. data/events.jsonl")
    connect = commands.add_parser(
        "fetch-connections", help="find how the events of a snapshot are connected, from Wikidata"
    )
    connect.add_argument("events", type=Path, help="JSONL file to read, e.g. data/events.jsonl")
    connect.add_argument("output", type=Path, help="JSONL file to write: data/connections.jsonl")
    leaders = commands.add_parser(
        "fetch-people", help="find who led in each event of a snapshot, from Wikipedia and Wikidata"
    )
    leaders.add_argument("events", type=Path, help="JSONL file to read, e.g. data/events.jsonl")
    leaders.add_argument("output", type=Path, help="JSONL file to write, e.g. data/people.jsonl")
    load = commands.add_parser(
        "import", help="apply migrations, then upsert a snapshot into the database"
    )
    load.add_argument("snapshot", type=Path, help="JSONL file to load, e.g. data/events.jsonl")
    load.add_argument("--people", type=Path, help="also load who led in them: data/people.jsonl")
    load.add_argument(
        "--connections", type=Path, help="also load how they are connected: data/connections.jsonl"
    )
    load.add_argument(
        "--causes", type=Path, help="also load causes stated by Wikipedia: data/causes.jsonl"
    )
    args = parser.parse_args(argv)

    if args.command == "migrate":
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            applied = migrate(conn)
            conn.commit()
        print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")
    elif args.command == "fetch":
        records = fetch_all(EVENT_TYPES + FAMOUS_EVENTS)
        fetch_world_war_countries(records)
        fetch_aliases(records)
        write_snapshot(records, args.output)
        print(f"wrote {len(records)} events to {args.output}")
    elif args.command == "fetch-connections":
        with args.events.open(encoding="utf-8") as handle:
            connections = fetch_connections(json.loads(line) for line in handle if line.strip())
        write_connections(connections, args.output)
        print(f"wrote {len(connections)} connections to {args.output}")
    elif args.command == "fetch-people":
        with args.events.open(encoding="utf-8") as handle:
            people = fetch_people(json.loads(line) for line in handle if line.strip())
        write_people(people, args.output)
        print(f"wrote {len(people)} people to {args.output}")
    elif args.command == "import":
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            migrate(conn)
            conn.commit()  # a migration's table locks must not block readers during the import
            result = import_snapshot(conn, args.snapshot)
            loaded = import_people(conn, args.people) if args.people else None
            connected = import_connections(conn, args.connections) if args.connections else None
            caused = import_causes(conn, args.causes) if args.causes else None
            conn.commit()
        print(f"imported {result.imported} events, skipped {result.skipped} undatable")
        if loaded is not None:
            print(f"imported {loaded} people")
        if connected is not None:
            print(f"imported {connected} connections")
        if caused is not None:
            print(f"imported {caused} causes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
