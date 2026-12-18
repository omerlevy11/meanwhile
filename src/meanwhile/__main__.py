"""Command line entry point: python -m meanwhile <command>."""

import argparse
import os
import sys
from pathlib import Path

import psycopg

from meanwhile.db import migrate
from meanwhile.fetch import EVENT_TYPES, fetch_all, write_snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meanwhile")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    fetch = commands.add_parser("fetch", help="download events from Wikidata into a snapshot")
    fetch.add_argument("output", type=Path, help="JSONL file to write, e.g. data/events.jsonl")
    args = parser.parse_args(argv)

    if args.command == "migrate":
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            applied = migrate(conn)
            conn.commit()
        print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")
    elif args.command == "fetch":
        records = fetch_all(EVENT_TYPES)
        write_snapshot(records, args.output)
        print(f"wrote {len(records)} events to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
