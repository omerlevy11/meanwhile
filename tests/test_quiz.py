import random
from typing import Any

import pytest

from meanwhile.quiz import date_question
from meanwhile.schemas import Event, Question, event_from_row

THIS_YEAR = 2026


def event(year: int, precision: str = "year", **overrides: Any) -> Event:
    row: dict[str, Any] = {
        "wikidata_id": "Q1",
        "label": "Battle of Somewhere",
        "description": None,
        "event_type": "battle",
        "start_year": year,
        "start_month": None,
        "start_day": None,
        "start_precision": precision,
        "end_year": None,
        "end_month": None,
        "end_day": None,
        "end_precision": None,
        "calendar": "gregorian",
        "earliest_year": year,
        "latest_year": year,
        "lat": None,
        "lon": None,
        "countries": [],
        "regions": [],
        "wikipedia_url": None,
    }
    return event_from_row(row | overrides)


def ask(asked: Event, seed: int = 0) -> Question:
    question = date_question(asked, random.Random(seed), this_year=THIS_YEAR)
    assert question is not None
    return question


def texts(question: Question) -> list[str]:
    return [option.text for option in question.options]


@pytest.mark.parametrize(
    ("year", "precision", "answer"),
    [
        (1815, "year", "1815"),
        (-215, "day", "216 BCE"),
        (1880, "decade", "1880s"),
        (1850, "century", "19th century"),
        (2025, "year", "2025"),
    ],
)
def test_date_question_has_four_different_dates_and_one_is_right(
    year: int, precision: str, answer: str
) -> None:
    for seed in range(50):
        question = ask(event(year, precision, start_month=7, start_day=29), seed)
        assert question.kind == "date"
        assert len(set(texts(question))) == 4
        assert texts(question)[question.answer] == answer


def test_right_date_can_be_in_any_place() -> None:
    assert {ask(event(1815), seed).answer for seed in range(50)} == {0, 1, 2, 3}


def test_dates_are_listed_in_order_of_time() -> None:
    for seed in range(20):
        years = [int(text) for text in texts(ask(event(1815), seed))]
        assert years == sorted(years)


def test_no_date_is_in_the_future() -> None:
    for seed in range(50):
        assert all(int(text) <= THIS_YEAR for text in texts(ask(event(2024), seed)))
        coarse = texts(ask(event(2020, "decade"), seed))
        assert all(int(text[:4]) <= THIS_YEAR for text in coarse)


def test_wrong_years_are_further_off_for_older_events() -> None:
    def spread(year: int) -> int:
        years = [int(text) for text in texts(ask(event(year)))]
        return years[-1] - years[0]

    assert spread(1000) > 3 * spread(1914)


def test_years_on_both_sides_of_year_one_say_which_era() -> None:
    for seed in range(50):
        options = texts(ask(event(9), seed))
        if any("BCE" in text for text in options):
            assert all(text.endswith((" BCE", " CE")) for text in options)


def test_long_events_are_asked_for_their_beginning() -> None:
    war = event(1914, end_year=1918, end_precision="year", latest_year=1918)
    assert ask(war).prompt == "When did it begin?"
    assert texts(ask(war))[ask(war).answer] == "1914"
    assert ask(event(1815)).prompt == "When did it happen?"


@pytest.mark.parametrize("event_type", ["war", "revolution", "siege", "genocide"])
def test_what_may_have_lasted_is_asked_for_its_beginning(event_type: str) -> None:
    # Without a known end, a later year could be a year when it was still going on.
    assert ask(event(2014, event_type=event_type)).prompt == "When did it begin?"


def test_no_date_question_when_the_only_date_may_be_the_end() -> None:
    # Wikidata dates the Cuban Revolution to 1959 and describes it as starting in 1953.
    description = "revolution starting in 1953, culminating in 1959"
    cuban = event(1959, event_type="revolution", description=description)
    assert date_question(cuban, random.Random(0), this_year=THIS_YEAR) is None
    assert ask(event(1953, event_type="revolution", description=description))


def test_dates_of_other_events_of_the_same_name_are_not_wrong_options() -> None:
    for seed in range(100):
        question = date_question(
            event(1941, label="Battle of Guam"),
            random.Random(seed),
            this_year=THIS_YEAR,
            namesakes=[(1944, 1944), (1936, 1938)],
        )
        assert question is not None
        assert not {"1944", "1936", "1937", "1938"} & set(texts(question))


@pytest.mark.parametrize(
    "label",
    ["1755 Lisbon earthquake", "Treaty of Paris (1763)", "1290s famine", "14th century crisis"],
)
def test_no_date_question_when_the_name_gives_it_away(label: str) -> None:
    assert date_question(event(1755, label=label), random.Random(0), this_year=THIS_YEAR) is None


@pytest.mark.parametrize(
    ("label", "year", "end_year"),
    [
        ("62 Pompeii earthquake", 62, None),
        ("92 BC Levant earthquake", -91, None),
        ("Roman–Parthian War of 58–63", 58, 63),
    ],
)
def test_no_date_question_when_a_short_year_is_in_the_name(
    label: str, year: int, end_year: int | None
) -> None:
    precision = "year" if end_year else None
    asked = event(year, label=label, end_year=end_year, end_precision=precision)
    assert date_question(asked, random.Random(0), this_year=THIS_YEAR) is None


def test_another_number_in_the_name_gives_nothing_away() -> None:
    assert ask(event(1982, label="Operation Dawn 5"))


def test_no_date_question_for_an_event_dated_only_to_a_millennium() -> None:
    asked = event(-2500, "millennium")
    assert date_question(asked, random.Random(0), this_year=THIS_YEAR) is None
