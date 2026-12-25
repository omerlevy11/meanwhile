"""Checks on data/causes.jsonl, which is put together by hand."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from meanwhile.importer import record_to_row

DATA = Path(__file__).parent.parent / "data"


def lines(name: str) -> Iterator[dict[str, Any]]:
    with (DATA / name).open(encoding="utf-8") as handle:
        for line in handle:
            yield json.loads(line)


def test_every_cause_joins_two_known_events_in_an_order_their_dates_allow() -> None:
    rows = {
        row["wikidata_id"]: row for event in lines("events.jsonl") if (row := record_to_row(event))
    }
    seen = set()
    for link in lines("causes.jsonl"):
        pair = (link["cause"], link["effect"])
        assert pair[0] != pair[1] and pair not in seen, link
        assert pair[::-1] not in seen, f"stated both ways: {link}"
        seen.add(pair)
        cause, effect = rows[link["cause"]], rows[link["effect"]]
        assert cause["earliest_year"] <= effect["latest_year"], link
        assert link["article"] and link["quote"], link
