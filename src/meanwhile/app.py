import os
import random
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path as FilePath
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import ConnectionPool
from pydantic import StringConstraints

from meanwhile import queries, quiz
from meanwhile.schemas import (
    Connections,
    Country,
    Event,
    Meanwhile,
    Neighbors,
    Period,
    Quiz,
    RegionEvents,
    SearchResults,
    StatedEvent,
    event_from_row,
    found_event_from_row,
    map_feature,
    stated_event_from_row,
)

WIKIDATA_ID = r"^Q[1-9][0-9]*$"
Region = Literal[
    "Africa", "Antarctica", "Asia", "Europe", "North America", "Oceania", "South America"
]
NO_NUL = r"^[^\x00]*$"  # PostgreSQL text can't hold NUL; reject it as a 422, not a 500
LON_HELP = (
    "Longitude. Values beyond ±180 wrap, so a map's raw bounds can be sent; "
    "if east is less than west after wrapping, the area crosses the antimeridian."
)
WORLDWIDE_REGIONS = 3
YEAR_HELP = "Astronomical year: 0 is 1 BCE, -215 is 216 BCE."


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    # Check each connection before use: a database that suspends when idle closes them.
    check = ConnectionPool.check_connection
    with ConnectionPool(url, min_size=1, max_size=10, check=check) as pool:
        pool.wait(timeout=10)  # fail at startup, not on the first request
        app.state.pool = pool
        yield


app = FastAPI(title="meanwhile", lifespan=lifespan)


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    pool: ConnectionPool = request.app.state.pool
    with pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


STATIC = FilePath(__file__).parent / "static"
PAGE = STATIC / "index.html"
MAP_PAGE = STATIC / "map.html"
STUDY_PAGE = STATIC / "study.html"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    """The Meanwhile page: a plain HTML page that calls the API below."""
    return FileResponse(PAGE, media_type="text/html")


@app.get("/map", include_in_schema=False)
def map_page() -> FileResponse:
    """A map of events with a known location, filtered by year with a slider."""
    return FileResponse(MAP_PAGE, media_type="text/html")


@app.get("/study", include_in_schema=False)
def study_page() -> FileResponse:
    """The visitor's saved events, and a quiz about them. The list stays in their browser."""
    return FileResponse(STUDY_PAGE, media_type="text/html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/events", response_model=SearchResults)
def search_events(
    conn: Conn,
    q: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=200,
            pattern=NO_NUL,
            description="Words in the names of the event or of someone who led in it, "
            "and years, like: waterloo 1815.",
        ),
    ] = None,
    from_year: Annotated[int | None, Query(description=YEAR_HELP)] = None,
    to_year: Annotated[int | None, Query(description=YEAR_HELP)] = None,
    region: Region | None = None,
    country: Annotated[str | None, Query(min_length=1, max_length=200, pattern=NO_NUL)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> SearchResults:
    """Events matching all given filters, most notable first.

    The period filter matches every event whose possible years overlap it. If no name
    matches `q`, the closest names are returned as a single page, marked `approximate`.
    """
    if from_year is not None and to_year is not None and from_year > to_year:
        raise HTTPException(status_code=422, detail="from_year must not be after to_year")
    rows = queries.search_events(
        conn,
        text=q,
        from_year=from_year,
        to_year=to_year,
        region=region,
        country=country,
        limit=limit + 1,  # one extra row says whether there is a next page
        offset=offset,
    )
    approximate = False
    if q is not None and not rows and offset == 0:
        rows = queries.similar_events(
            conn,
            text=q,
            from_year=from_year,
            to_year=to_year,
            region=region,
            country=country,
            limit=limit,
        )
        approximate = bool(rows)
    return SearchResults(
        events=[found_event_from_row(row) for row in rows[:limit]],
        next_offset=offset + limit if len(rows) > limit else None,
        approximate=approximate,
    )


@app.get("/countries", response_model=list[Country])
def list_countries(conn: Conn) -> list[Country]:
    """The names the `country` filter accepts, those with the most events first."""
    return [Country(**row) for row in queries.countries(conn)]


@app.get("/events/{wikidata_id}", response_model=Event)
def get_event(
    conn: Conn,
    wikidata_id: Annotated[str, Path(pattern=WIKIDATA_ID, examples=["Q179591"])],
) -> Event:
    """One event, with its dates as precise as the source allows and a link to the source."""
    row = queries.get_event(conn, wikidata_id)
    if row is None:
        raise HTTPException(status_code=404, detail="event not found")
    return event_from_row(row)


@app.get("/events/{wikidata_id}/meanwhile", response_model=Meanwhile)
def get_meanwhile(
    conn: Conn,
    wikidata_id: Annotated[str, Path(pattern=WIKIDATA_ID, examples=["Q179591"])],
    years: Annotated[
        int, Query(ge=0, le=100, description="Widen the period by this many years each side.")
    ] = 10,
    per_region: Annotated[int, Query(ge=1, le=10)] = 6,
) -> Meanwhile:
    """What else was happening elsewhere in the world at the time of this event."""
    row = queries.get_event(conn, wikidata_id)
    if row is None:
        raise HTTPException(status_code=404, detail="event not found")
    period = Period(from_year=row["earliest_year"] - years, to_year=row["latest_year"] + years)
    # An event across much of the world has no "elsewhere": compare it with every region.
    # One with a map location is local, even if its country (Ottoman Empire) spans three.
    worldwide = row["lat"] is None and len(row["regions"]) >= WORLDWIDE_REGIONS
    rows = queries.meanwhile(
        conn,
        wikidata_id=wikidata_id,
        from_year=period.from_year,
        to_year=period.to_year,
        exclude_regions=[] if worldwide else row["regions"],
        per_region=per_region,
    )
    grouped: dict[str, list[Event]] = {}
    for other in rows:
        grouped.setdefault(other["meanwhile_region"], []).append(event_from_row(other))
    return Meanwhile(
        event=event_from_row(row),
        period=period,
        regions=[RegionEvents(region=r, events=events) for r, events in grouped.items()],
    )


@app.get("/events/{wikidata_id}/connections", response_model=Connections)
def get_connections(
    conn: Conn,
    wikidata_id: Annotated[str, Path(pattern=WIKIDATA_ID, examples=["Q48314"])],
    parts: Annotated[int, Query(ge=1, le=1000, description="The most parts to return.")] = 8,
) -> Connections:
    """What the event is part of, what led to it, what it led to, and what belongs to it."""
    if queries.get_event(conn, wikidata_id) is None:
        raise HTTPException(status_code=404, detail="event not found")
    linked: dict[str, list[StatedEvent]] = {}
    rows = queries.linked_events(conn, wikidata_id)
    for row in rows:
        linked.setdefault(row["link"], []).append(stated_event_from_row(row))
    wholes = queries.wholes(conn, wikidata_id)
    part_rows = queries.parts(conn, wikidata_id, limit=parts)
    return Connections(
        part_of=[event_from_row(row) for row in wholes],
        causes=linked.get("causes", []),
        results=linked.get("results", []),
        before=[event_from_row(row) for row in rows if row["link"] == "before"],
        after=[event_from_row(row) for row in rows if row["link"] == "after"],
        neighbors=_neighbors(conn, wikidata_id, wholes),
        parts=[event_from_row(row) for row in part_rows],
        parts_total=part_rows[0]["total"] if part_rows else 0,
    )


def _neighbors(
    conn: psycopg.Connection, wikidata_id: str, wholes: list[dict[str, Any]]
) -> Neighbors | None:
    """Within the closest whole that has any."""
    for whole in wholes:
        if not whole["direct"]:
            continue
        rows = queries.neighbors(conn, wikidata_id, within=whole["wikidata_id"], each_side=2)
        if rows:
            return Neighbors(
                within=event_from_row(whole),
                before=[event_from_row(row) for row in rows if row["side"] == "before"],
                after=[event_from_row(row) for row in rows if row["side"] == "after"],
            )
    return None


@app.get("/quiz", response_model=Quiz)
def get_quiz(
    conn: Conn,
    response: Response,
    event: Annotated[
        list[Annotated[str, StringConstraints(pattern=WIKIDATA_ID)]],
        Query(min_length=1, max_length=100, description="The events to ask about, by Wikidata ID."),
    ],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> Quiz:
    """Multiple-choice questions about the dates, causes and results of the given events.

    Every call picks new questions. Events that aren't in the dataset are left out.
    """
    response.headers["Cache-Control"] = "no-store"
    return Quiz(
        questions=quiz.questions(
            conn, event, random.Random(), limit=limit, this_year=date.today().year
        )
    )


class GeoJSONResponse(JSONResponse):
    media_type = "application/geo+json"


@app.get("/map/events", response_class=GeoJSONResponse)
def map_events(
    conn: Conn,
    west: Annotated[float, Query(ge=-1e6, le=1e6, description=LON_HELP)],
    south: Annotated[float, Query(ge=-90, le=90)],
    east: Annotated[float, Query(ge=-1e6, le=1e6, description=LON_HELP)],
    north: Annotated[float, Query(ge=-90, le=90)],
    from_year: Annotated[int, Query(description=YEAR_HELP)],
    to_year: Annotated[int, Query(description=YEAR_HELP)],
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> dict[str, Any]:
    """Events with a known location in a map area and year range, as GeoJSON.

    The most notable come first; `truncated` says whether more matched than `limit`.
    """
    if south > north:
        raise HTTPException(status_code=422, detail="south must not be greater than north")
    if from_year > to_year:
        raise HTTPException(status_code=422, detail="from_year must not be after to_year")
    rows = queries.map_events(
        conn,
        west=west,
        south=south,
        east=east,
        north=north,
        from_year=from_year,
        to_year=to_year,
        limit=limit + 1,
    )
    return {
        "type": "FeatureCollection",
        "truncated": len(rows) > limit,
        "features": [map_feature(row) for row in rows[:limit]],
    }
