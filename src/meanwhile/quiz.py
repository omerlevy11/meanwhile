"""Multiple-choice questions about events: when they were, what led to them, what they led to.

Right answers are the dates, causes and results in the database, as its sources state them.
Wrong options are wrong for certain: another date, or an event that the years rule out.
"""

import random
import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Literal

import psycopg

from meanwhile import queries
from meanwhile.dates import Calendar, HistoricalDate, Precision, format_date
from meanwhile.schemas import (
    Event,
    Option,
    Question,
    event_from_row,
    stated_event_from_row,
)

WRONG_OPTIONS = 3
WRONG_POOL = 12  # the wrong options are picked from this many, so they vary between quizzes

# Without an end date these may have gone on for years; a battle or a treaty hardly did.
_LASTING_TYPES = {"war", "disease outbreak", "era", "famine", "military campaign", "rebellion"}
_DATE_IN_NAME = re.compile(r"\d{3}|century", re.IGNORECASE)
_UNIT = {Precision.CENTURY: 100, Precision.DECADE: 10}

Kind = Literal["date", "cause", "result"]


def _date_texts(dates: Sequence[HistoricalDate]) -> list[str]:
    texts = [format_date(date) for date in dates]
    if any(text.endswith("BCE") for text in texts):
        # "30 BCE" next to "14" would read as 14 BCE.
        texts = [text if text.endswith("BCE") else f"{text} CE" for text in texts]
    return texts


def date_question(event: Event, rng: random.Random, *, this_year: int) -> Question | None:
    """Ask for the year an event began, or its decade or century when no more is known.

    None when the name gives it away ("1755 Lisbon earthquake") or the date is too vague.
    """
    start, end = event.date.start, event.date.end
    precision = min(Precision[start.precision.upper()], Precision.YEAR)
    if precision is Precision.MILLENNIUM or _DATE_IN_NAME.search(event.label or ""):
        return None

    if precision is Precision.YEAR:
        # Two to four years apart for a recent event, dozens for an ancient one.
        smallest = max(2, (this_year - start.year) // 50)
        gaps = [rng.randint(smallest, 2 * smallest) for _ in range(WRONG_OPTIONS)]
    else:
        gaps = [rng.randint(1, 2) * _UNIT[precision] for _ in range(WRONG_OPTIONS)]

    choices = []  # one for each place the right answer can take without a date in the future
    for place in range(WRONG_OPTIONS + 1):
        years = [
            start.year - sum(gaps[i:place]) if i < place else start.year + sum(gaps[place:i])
            for i in range(WRONG_OPTIONS + 1)
        ]
        dates = [HistoricalDate(year, None, None, precision, Calendar.UNKNOWN) for year in years]
        if place == WRONG_OPTIONS or dates[-1].year_range()[0] <= this_year:
            choices.append((place, _date_texts(dates)))
    answer, texts = rng.choice(choices)
    if len(set(texts)) < len(texts):
        return None

    lasted = event.event_type in _LASTING_TYPES if end is None else end.year != start.year
    return Question(
        kind="date",
        event=event,
        prompt="When did it begin?" if lasted else "When did it happen?",
        options=[Option(text=text, event=None) for text in texts],
        answer=answer,
        quote=None,
    )


def _link_question(
    conn: psycopg.Connection,
    event: Event,
    kind: Literal["cause", "result"],
    links: list[dict[str, Any]],
    rng: random.Random,
    *,
    this_year: int,
) -> Question | None:
    """Ask for one of the event's causes or results. None without enough wrong options."""
    right = stated_event_from_row(rng.choice(links))
    rows = queries.wrong_options(
        conn,
        kind,
        earliest_year=event.date.earliest_year,
        latest_year=event.date.latest_year,
        regions=event.regions,
        linked=[event.id, *(row["wikidata_id"] for row in links)],
        years=max(30, (this_year - event.date.earliest_year) // 10),
        limit=WRONG_POOL,
    )
    rng.shuffle(rows)
    by_name: dict[str | None, Event] = {}
    for row in rows:
        by_name.setdefault(row["label"], event_from_row(row))
    names = {event.label, *(row["label"] for row in links)}
    wrong = [other for name, other in by_name.items() if name not in names][:WRONG_OPTIONS]
    if len(wrong) < WRONG_OPTIONS:
        return None
    answer = rng.randrange(WRONG_OPTIONS + 1)
    options: list[Event] = [*wrong[:answer], right, *wrong[answer:]]
    return Question(
        kind=kind,
        event=event,
        prompt="Which of these led to it?" if kind == "cause" else "Which of these did it lead to?",
        options=[
            Option(text=option.label or "", event=Event(**option.model_dump(exclude={"quote"})))
            for option in options
        ],
        answer=answer,
        quote=right.quote,
    )


def questions(
    conn: psycopg.Connection,
    ids: Sequence[str],
    rng: random.Random,
    *,
    limit: int,
    this_year: int,
) -> list[Question]:
    """Up to `limit` questions, one about each event before a second about any."""
    unique = list(dict.fromkeys(ids))
    events = {row["wikidata_id"]: event_from_row(row) for row in queries.named_events(conn, unique)}
    links: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in queries.causes_and_results(conn, unique):
        links[row["asked"], row["link"]].append(row)

    left: dict[str, list[Kind]] = {}
    for qid in rng.sample(sorted(events), len(events)):
        kinds: list[Kind] = ["date"]
        if (qid, "cause") in links:
            kinds.append("cause")
        if (qid, "result") in links:
            kinds.append("result")
        rng.shuffle(kinds)
        left[qid] = kinds

    asked: list[Question] = []
    while any(left.values()) and len(asked) < limit:
        for qid, kinds in left.items():
            question = None
            while kinds and question is None and len(asked) < limit:
                kind = kinds.pop()
                if kind == "date":
                    question = date_question(events[qid], rng, this_year=this_year)
                else:
                    question = _link_question(
                        conn, events[qid], kind, links[qid, kind], rng, this_year=this_year
                    )
            if question is not None:
                asked.append(question)
    return _dates_first(asked)


def _dates_first(asked: list[Question]) -> list[Question]:
    """Ask for an event's date before its other questions, whose answers show the date."""
    of_event: dict[str, list[Question]] = defaultdict(list)
    for question in sorted(asked, key=lambda question: question.kind != "date"):
        of_event[question.event.id].append(question)
    return [of_event[question.event.id].pop(0) for question in asked]
