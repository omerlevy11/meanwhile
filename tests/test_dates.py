import pytest

from meanwhile.dates import (
    Calendar,
    HistoricalDate,
    Precision,
    format_year,
    parse_wikidata_time,
)

GREGORIAN = "http://www.wikidata.org/entity/Q1985727"
JULIAN = "http://www.wikidata.org/entity/Q1985786"


def test_day_precision_bce_date_keeps_all_parts() -> None:
    # Battle of Cannae as returned by the Wikidata Query Service.
    date = parse_wikidata_time("-0215-07-29T00:00:00Z", 11, GREGORIAN)

    assert date == HistoricalDate(
        year=-215, month=7, day=29, precision=Precision.DAY, calendar=Calendar.GREGORIAN
    )


def test_year_precision_drops_placeholder_month_and_day() -> None:
    # Battle of the 300 Champions: year only, stored as -0545-01-01.
    date = parse_wikidata_time("-0545-01-01T00:00:00Z", 9, GREGORIAN)

    assert date.year == -545
    assert date.month is None
    assert date.day is None
    assert date.precision is Precision.YEAR


def test_month_precision_drops_placeholder_day() -> None:
    date = parse_wikidata_time("-1273-05-01T00:00:00Z", 10, GREGORIAN)

    assert (date.year, date.month, date.day) == (-1273, 5, None)


def test_zero_month_and_day_are_unknown() -> None:
    date = parse_wikidata_time("+1402-00-00T00:00:00Z", 11, GREGORIAN)

    assert (date.year, date.month, date.day) == (1402, None, None)


def test_julian_calendar_is_recorded() -> None:
    date = parse_wikidata_time("1402-07-29T00:00:00Z", 11, JULIAN)

    assert date.calendar is Calendar.JULIAN


def test_missing_calendar_is_unknown() -> None:
    date = parse_wikidata_time("1402-07-29T00:00:00Z", 11, None)

    assert date.calendar is Calendar.UNKNOWN


@pytest.mark.parametrize(
    ("value", "precision", "expected"),
    [
        ("1883-08-27T00:00:00Z", 11, (1883, 1883)),
        ("1883-01-01T00:00:00Z", 9, (1883, 1883)),
        ("1883-01-01T00:00:00Z", 8, (1880, 1889)),
        ("1850-01-01T00:00:00Z", 7, (1800, 1899)),
        ("1500-01-01T00:00:00Z", 6, (1000, 1999)),
        ("-0215-01-01T00:00:00Z", 8, (-220, -211)),
    ],
)
def test_year_range_covers_the_precision(
    value: str, precision: int, expected: tuple[int, int]
) -> None:
    assert parse_wikidata_time(value, precision, GREGORIAN).year_range() == expected


@pytest.mark.parametrize("precision", [0, 5, 12, 14])
def test_unsupported_precision_is_rejected(precision: int) -> None:
    with pytest.raises(ValueError, match="precision"):
        parse_wikidata_time("1883-08-27T00:00:00Z", precision, GREGORIAN)


@pytest.mark.parametrize("value", ["", "1883", "yesterday", "1883-13-01T00:00:00Z"])
def test_malformed_value_is_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        parse_wikidata_time(value, 11, GREGORIAN)


@pytest.mark.parametrize(
    ("year", "expected"),
    [(1883, "1883 CE"), (1, "1 CE"), (0, "1 BCE"), (-215, "216 BCE"), (-1273, "1274 BCE")],
)
def test_format_year_uses_bce_ce(year: int, expected: str) -> None:
    assert format_year(year) == expected
