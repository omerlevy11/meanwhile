"""Command line entry point: python -m meanwhile <command>."""

import argparse
import os
import sys

import psycopg

from meanwhile.db import migrate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meanwhile")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply pending database migrations")
    args = parser.parse_args(argv)

    if args.command == "migrate":
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            applied = migrate(conn)
            conn.commit()
        print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
