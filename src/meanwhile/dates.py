"""Historical dates as Wikidata describes them: astronomical year, optional
month and day, a precision, and the calendar the date was entered in.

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

_TIME_PATTERN = re.compile(r"^([+-]?)(\d{1,16})-(\d{2})-(\d{2})T")


@dataclass(frozen=True)
class HistoricalDate:
    year: int
    month: int | None
    day: int | None
    precision: Precision
    calendar: Calendar

    def year_range(self) -> tuple[int, int]:
        """Earliest and latest astronomical year this date can refer to."""
        size = _BUCKET_SIZE.get(self.precision)
        if size is None:
            return (self.year, self.year)
        start = self.year // size * size
        return (start, start + size - 1)


def parse_wikidata_time(value: str, precision: int, calendar_model: str | None) -> HistoricalDate:
    """Parse a time value, precision code and calendar model URI from Wikidata."""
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

    return HistoricalDate(
        year=year,
        month=month,
        day=day,
        precision=parsed_precision,
        calendar=_CALENDARS.get(calendar_model or "", Calendar.UNKNOWN),
    )


def format_year(year: int) -> str:
    """Render an astronomical year with BCE/CE, e.g. -215 -> '216 BCE'."""
    if year <= 0:
        return f"{1 - year} BCE"
    return f"{year} CE"
