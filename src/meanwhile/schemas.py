"""API response models and the mapping from database rows to them."""

import urllib.parse
from typing import Any, Literal

from pydantic import BaseModel, Field

from meanwhile.dates import Calendar, HistoricalDate, Precision, format_date


class DatePart(BaseModel):
    year: int
    month: int | None
    day: int | None
    precision: str


class EventDate(BaseModel):
    display: str = Field(
        description="Readable date, Julian or Gregorian (see `calendar`), "
        "never more precise than the source."
    )
    start: DatePart
    end: DatePart | None
    calendar: str
    earliest_year: int
    latest_year: int


class Location(BaseModel):
    lat: float
    lon: float


class Source(BaseModel):
    wikidata_url: str
    wikipedia_url: str | None


class Event(BaseModel):
    id: str
    label: str | None
    description: str | None
    event_type: str
    date: EventDate
    location: Location | None
    countries: list[str]
    regions: list[str]
    source: Source


class FoundEvent(Event):
    matched_people: list[str] = Field(
        description="People who led in the event and match the searched text, most notable "
        "first. Empty when only the event's own name matches."
    )


class SearchResults(BaseModel):
    events: list[FoundEvent]
    next_offset: int | None = Field(
        description="Offset of the next page, or null when this is the last page."
    )
    approximate: bool = Field(
        description="True when nothing matched the text and these are the closest names instead."
    )


class Country(BaseModel):
    name: str
    events: int


class Period(BaseModel):
    from_year: int
    to_year: int


class RegionEvents(BaseModel):
    region: str
    events: list[Event]


class Meanwhile(BaseModel):
    event: Event
    period: Period = Field(
        description="Astronomical years compared: the event's possible years, widened by `years`."
    )
    regions: list[RegionEvents] = Field(
        description="Regions other than the event's own that have events in the period, "
        "alphabetically. An event across three or more regions with no single location is "
        "compared with every region. Events with no known region are not included."
    )


class Quote(BaseModel):
    text: str
    article: str
    url: str


class StatedEvent(Event):
    quote: Quote | None = Field(
        description="The sentence of English Wikipedia (CC BY-SA 4.0) that says so, or null when "
        "only Wikidata does."
    )


class Neighbors(BaseModel):
    within: Event
    before: list[Event]
    after: list[Event]


class Connections(BaseModel):
    """How an event is connected to others, as Wikidata states it. Lists are in order of time."""

    part_of: list[Event] = Field(
        description="What the event belongs to, the shortest first: a campaign, then its war."
    )
    causes: list[StatedEvent]
    results: list[StatedEvent]
    before: list[Event] = Field(description="Events Wikidata names as coming just before.")
    after: list[Event] = Field(description="Events Wikidata names as coming just after.")
    neighbors: Neighbors | None = Field(
        description="The closest events in time that belong to the same event, by their dates. "
        "Null when there are none, or when the event's day, month or year isn't known."
    )
    parts: list[Event] = Field(description="The most notable events that belong to this one.")
    parts_total: int


class Option(BaseModel):
    text: str
    event: Event | None = Field(
        description="The event this option names, or null when the option is a date."
    )


class Question(BaseModel):
    kind: Literal["date", "cause", "result"]
    event: Event = Field(description="The event the question is about.")
    prompt: str
    options: list[Option]
    answer: int = Field(description="Position of the right option in `options`, from 0.")
    quote: Quote | None = Field(
        description="The sentence of English Wikipedia (CC BY-SA 4.0) that states the right cause "
        "or result, or null when only Wikidata does."
    )


class Quiz(BaseModel):
    questions: list[Question]


def _historical(row: dict[str, Any], prefix: str) -> HistoricalDate | None:
    if row[f"{prefix}_year"] is None:
        return None
    return HistoricalDate(
        year=row[f"{prefix}_year"],
        month=row[f"{prefix}_month"],
        day=row[f"{prefix}_day"],
        precision=Precision[row[f"{prefix}_precision"].upper()],
        calendar=Calendar(row["calendar"]),
    )


def _part(date: HistoricalDate) -> DatePart:
    return DatePart(
        year=date.year, month=date.month, day=date.day, precision=date.precision.name.lower()
    )


def _display(start: HistoricalDate, end: HistoricalDate | None) -> str:
    if end is None:
        return format_date(start)
    end_text = format_date(end)
    if start.year <= 0 < end.year:
        end_text += " CE"  # "30 BCE – 14" would read as 14 BCE
    return f"{format_date(start)} – {end_text}"


def event_from_row(row: dict[str, Any]) -> Event:
    start = _historical(row, "start")
    if start is None:
        raise ValueError(f"event {row['wikidata_id']} has no start date")
    end = _historical(row, "end")
    display = _display(start, end)
    location = None if row["lat"] is None else Location(lat=row["lat"], lon=row["lon"])
    return Event(
        id=row["wikidata_id"],
        label=row["label"],
        description=row["description"],
        event_type=row["event_type"],
        date=EventDate(
            display=display,
            start=_part(start),
            end=_part(end) if end else None,
            calendar=row["calendar"],
            earliest_year=row["earliest_year"],
            latest_year=row["latest_year"],
        ),
        location=location,
        countries=row["countries"],
        regions=row["regions"],
        source=Source(
            wikidata_url=f"https://www.wikidata.org/wiki/{row['wikidata_id']}",
            wikipedia_url=row["wikipedia_url"],
        ),
    )


def found_event_from_row(row: dict[str, Any]) -> FoundEvent:
    return FoundEvent(**dict(event_from_row(row)), matched_people=row["matched_people"])


def stated_event_from_row(row: dict[str, Any]) -> StatedEvent:
    quote = None
    if row["quote"] is not None:
        title = row["quote_article"]
        path = urllib.parse.quote(title.replace(" ", "_"))
        url = f"https://en.wikipedia.org/wiki/{path}"
        quote = Quote(text=row["quote"], article=title, url=url)
    return StatedEvent(**event_from_row(row).model_dump(), quote=quote)


def map_feature(row: dict[str, Any]) -> dict[str, Any]:
    """A GeoJSON point feature with just what a map marker needs."""
    event = event_from_row(row)
    if event.location is None:
        raise ValueError(f"event {event.id} has no location")
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [event.location.lon, event.location.lat]},
        "properties": {
            "id": event.id,
            "label": event.label,
            "event_type": event.event_type,
            "date": event.date.display,
            "earliest_year": event.date.earliest_year,
            "latest_year": event.date.latest_year,
        },
    }
