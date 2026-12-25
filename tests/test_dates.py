import pytest

from meanwhile.dates import (
    Calendar,
    HistoricalDate,
    Precision,
    format_date,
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


@pytest.mark.parametrize(
    ("from_wikidata", "original"),
    [
        ("1066-10-20T00:00:00Z", (1066, 10, 14)),  # Battle of Hastings
        ("1415-11-03T00:00:00Z", (1415, 10, 25)),  # Battle of Agincourt
        ("-0215-07-29T00:00:00Z", (-215, 8, 2)),  # Battle of Cannae
        ("-0043-03-13T00:00:00Z", (-43, 3, 15)),  # Ides of March
        ("1101-01-05T00:00:00Z", (1100, 12, 29)),  # the year can change too
        ("1500-03-10T00:00:00Z", (1500, 2, 29)),  # a leap day only the Julian calendar has
        ("1582-10-14T00:00:00Z", (1582, 10, 4)),  # its last day
    ],
)
def test_julian_days_are_converted_back(from_wikidata: str, original: tuple[int, int, int]) -> None:
    # The query service returns every full date converted to the Gregorian calendar.
    date = parse_wikidata_time(from_wikidata, 11, JULIAN)

    assert (date.year, date.month, date.day) == original
    assert date.calendar is Calendar.JULIAN


def test_julian_months_and_years_are_not_converted() -> None:
    # The query service converts only full dates: these are still as entered.
    month = parse_wikidata_time("1293-08-01T00:00:00Z", 10, JULIAN)
    year = parse_wikidata_time("1274-01-01T00:00:00Z", 9, JULIAN)

    assert (month.year, month.month, month.day) == (1293, 8, None)
    assert (year.year, year.month, year.day) == (1274, None, None)


def test_modern_julian_days_stay_gregorian() -> None:
    # The October Revolution: 25 October in Russia, 7 November everywhere else.
    date = parse_wikidata_time("1917-11-07T00:00:00Z", 11, JULIAN)

    assert (date.year, date.month, date.day) == (1917, 11, 7)
    assert date.calendar is Calendar.GREGORIAN


def test_missing_calendar_is_unknown() -> None:
    date = parse_wikidata_time("1402-07-29T00:00:00Z", 11, None)

    assert date.calendar is Calendar.UNKNOWN


# Wikidata reads century and millennium precision as ordinal periods: "Any date in range
# 1801-1900 with precision 7 is interpreted as 19th century" (Help:Dates). Decades are
# 2010-2019 style. BCE periods mirror that on historical years (1st century BCE = 100-1 BCE).
@pytest.mark.parametrize(
    ("value", "precision", "expected"),
    [
        ("1883-08-27T00:00:00Z", 11, (1883, 1883)),
        ("1883-01-01T00:00:00Z", 9, (1883, 1883)),
        ("1883-01-01T00:00:00Z", 8, (1880, 1889)),
        ("1850-01-01T00:00:00Z", 7, (1801, 1900)),
        ("1801-01-01T00:00:00Z", 7, (1801, 1900)),
        ("1900-01-01T00:00:00Z", 7, (1801, 1900)),
        ("1901-01-01T00:00:00Z", 7, (1901, 2000)),
        ("1500-01-01T00:00:00Z", 6, (1001, 2000)),
        ("2000-01-01T00:00:00Z", 6, (1001, 2000)),
        ("0005-01-01T00:00:00Z", 8, (1, 9)),
        # -0215 is 216 BCE: the 210s BCE are 219-210 BCE, i.e. astronomical -218..-209.
        ("-0215-01-01T00:00:00Z", 8, (-218, -209)),
        # 51 BCE and 1 BCE are in the 1st century BCE: 100-1 BCE, astronomical -99..0.
        ("-0050-01-01T00:00:00Z", 7, (-99, 0)),
        ("0000-01-01T00:00:00Z", 7, (-99, 0)),
        # 101 BCE is in the 2nd century BCE: 200-101 BCE.
        ("-0100-01-01T00:00:00Z", 7, (-199, -100)),
        ("-0500-01-01T00:00:00Z", 6, (-999, 0)),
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


@pytest.mark.parametrize(
    ("value", "precision", "expected"),
    [
        ("-0215-07-29T00:00:00Z", 11, "29 July 216 BCE"),
        ("1916-07-01T00:00:00Z", 11, "1 July 1916"),
        ("-1273-05-01T00:00:00Z", 10, "May 1274 BCE"),
        ("-0545-01-01T00:00:00Z", 9, "546 BCE"),
        ("1883-01-01T00:00:00Z", 9, "1883"),
        ("1883-01-01T00:00:00Z", 8, "1880s"),
        ("-0215-01-01T00:00:00Z", 8, "210s BCE"),
        ("1850-01-01T00:00:00Z", 7, "19th century"),
        ("1900-01-01T00:00:00Z", 7, "19th century"),
        ("2001-01-01T00:00:00Z", 7, "21st century"),
        ("1201-01-01T00:00:00Z", 7, "13th century"),
        ("1101-01-01T00:00:00Z", 7, "12th century"),
        ("-0050-01-01T00:00:00Z", 7, "1st century BCE"),
        ("-0150-01-01T00:00:00Z", 7, "2nd century BCE"),
        ("1500-01-01T00:00:00Z", 6, "2nd millennium"),
        ("-2500-01-01T00:00:00Z", 6, "3rd millennium BCE"),
    ],
)
def test_format_date_shows_only_what_is_known(value: str, precision: int, expected: str) -> None:
    assert format_date(parse_wikidata_time(value, precision, GREGORIAN)) == expected
