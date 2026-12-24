import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from psycopg_pool import ConnectionPool

from meanwhile import queries
from meanwhile.schemas import Event, event_from_row

WIKIDATA_ID = r"^Q[1-9][0-9]*$"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    with ConnectionPool(url, min_size=1, max_size=10) as pool:
        pool.wait(timeout=10)  # fail at startup, not on the first request
        app.state.pool = pool
        yield


app = FastAPI(title="meanwhile", lifespan=lifespan)


def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    pool: ConnectionPool = request.app.state.pool
    with pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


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
