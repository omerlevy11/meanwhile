"""Historical dates as Wikidata describes them: astronomical year, optional
month and day, a precision, and the calendar it is expressed in.

Years are astronomical, as the Wikidata Query Service returns them: year 0 is
1 BCE and -215 is 216 BCE. Parts finer than the precision are unknown and kept
as None, never filled in.
"""

import re
from dataclasses import dataclass
from enum import Enum, IntEnum


class Precision(IntEnum):
    """Wikidata time precision codes that this project supports."""

    MILLENNIUM = 6
    CENTURY = 7
    DECADE = 8
    YEAR = 9
    MONTH = 10
    DAY = 11


class Calendar(Enum):
    GREGORIAN = "gregorian"
    JULIAN = "julian"
    UNKNOWN = "unknown"


_CALENDARS = {
    "http://www.wikidata.org/entity/Q1985727": Calendar.GREGORIAN,
    "http://www.wikidata.org/entity/Q1985786": Calendar.JULIAN,
}

_BUCKET_SIZE = {Precision.DECADE: 10, Precision.CENTURY: 100, Precision.MILLENNIUM: 1000}


def _period(year: int, precision: Precision) -> tuple[bool, int]:
    """(is BCE, period number) for a coarse precision: decade 188 = 1880s, century 19."""
    bce = year <= 0
    historical = 1 - year if bce else year
    size = _BUCKET_SIZE[precision]
    if precision is Precision.DECADE:
        return (bce, historical // size)
    return (bce, -(-historical // size))  # ceiling: 1801..1900 -> 19


_FIRST_GREGORIAN_DAY = (1582, 10, 15)


def _gregorian_to_julian(year: int, month: int, day: int) -> tuple[int, int, int]:
    """The same day in the Julian calendar, by way of its Julian day number."""
    # Years that start in March put the leap day last; the arithmetic works for BCE years too.
    shift = (14 - month) // 12
    y, m = year + 4800 - shift, month + 12 * shift - 3
    number = day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045

    c = number + 32082
    d = (4 * c + 3) // 1461
    e = c - 1461 * d // 4
    m = (5 * e + 2) // 153
    return (d - 4800 + m // 10, m + 3 - 12 * (m // 10), e - (153 * m + 2) // 5 + 1)


_TIME_PATTERN = re.compile(r"^([+-]?)(\d{1,16})-(\d{2})-(\d{2})T")


@dataclass(frozen=True)
class HistoricalDate:
    year: int
    month: int | None
    day: int | None
    precision: Precision
    calendar: Calendar

    def year_range(self) -> tuple[int, int]:
        """Earliest and latest astronomical year this date can refer to.

        Follows Wikidata's reading (Help:Dates): decades are 1880-1889, centuries and
        millennia are ordinal (19th century = 1801-1900). BCE periods mirror that on
        historical years (1st century BCE = 100-1 BCE; the 210s BCE = 219-210 BCE).
        """
        size = _BUCKET_SIZE.get(self.precision)
        if size is None:
            return (self.year, self.year)
        bce, number = _period(self.year, self.precision)
        if self.precision is Precision.DECADE:
            first, last = max(number * size, 1), number * size + size - 1
        else:
            first, last = (number - 1) * size + 1, number * size
        if bce:  # historical BCE years -> astronomical, earliest first
            return (1 - last, 1 - first)
        return (first, last)


def parse_wikidata_time(value: str, precision: int, calendar_model: str | None) -> HistoricalDate:
    """Parse a time value, precision code and calendar model URI from Wikidata.

    The query service converts full dates to the Gregorian calendar, but not those with only a
    month or a year. Julian days are converted back, so Hastings is on 14 October 1066 and not
    the 20th. From 15 October 1582, when the Gregorian calendar began, days stay Gregorian, so
    all modern events share one calendar.
    """
    try:
        parsed_precision = Precision(precision)
    except ValueError:
        raise ValueError(f"unsupported Wikidata time precision: {precision}") from None

    match = _TIME_PATTERN.match(value)
    if match is None:
        raise ValueError(f"malformed Wikidata time value: {value!r}")
    sign, year_text, month_text, day_text = match.groups()

    year = int(year_text) * (-1 if sign == "-" else 1)
    month = int(month_text) or None
    day = int(day_text) or None
    if month is not None and month > 12:
        raise ValueError(f"malformed Wikidata time value: {value!r}")
    if day is not None and day > 31:
        raise ValueError(f"malformed Wikidata time value: {value!r}")

    if parsed_precision < Precision.MONTH:
        month = None
    if parsed_precision < Precision.DAY or month is None:
        day = None

    calendar = _CALENDARS.get(calendar_model or "", Calendar.UNKNOWN)
    if calendar is Calendar.JULIAN and month is not None and day is not None:
        if (year, month, day) >= _FIRST_GREGORIAN_DAY:
            calendar = Calendar.GREGORIAN
        else:
            year, month, day = _gregorian_to_julian(year, month, day)

    return HistoricalDate(
        year=year,
        month=month,
        day=day,
        precision=parsed_precision,
        calendar=calendar,
    )


def format_year(year: int) -> str:
    """Render an astronomical year with BCE/CE, e.g. -215 -> '216 BCE'."""
    if year <= 0:
        return f"{1 - year} BCE"
    return f"{year} CE"


_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _plain_year(year: int) -> str:
    """CE years without a suffix, BCE years with one: 1883, 216 BCE."""
    return str(year) if year > 0 else f"{1 - year} BCE"


def _ordinal(number: int) -> str:
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"


def format_date(date: HistoricalDate) -> str:
    """Human-readable date that claims no more than the precision supports.

    "29 July 216 BCE", "May 1274 BCE", "1883", "1880s", "19th century", "1st century BCE".
    """
    if date.precision >= Precision.YEAR:
        parts = [_plain_year(date.year)]
        if date.month is not None:
            parts.insert(0, _MONTHS[date.month - 1])
            if date.day is not None:
                parts.insert(0, str(date.day))
        return " ".join(parts)

    bce, number = _period(date.year, date.precision)
    suffix = " BCE" if bce else ""
    if date.precision is Precision.DECADE:
        return f"{number * 10}s{suffix}"
    unit = "century" if date.precision is Precision.CENTURY else "millennium"
    return f"{_ordinal(number)} {unit}{suffix}"
