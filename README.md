# meanwhile

Explore historical events by place and period, and answer one question: what else was happening in the world at that time?

Work in progress. Setup, schema notes and dataset attribution will follow with v0.1.

## Development

Requires Docker, or Python 3.12 with [uv](https://docs.astral.sh/uv/).

```sh
docker compose up --build        # API on http://localhost:8000, PostGIS on 5432
curl localhost:8000/health

uv sync                          # local tooling
docker compose up -d --wait db
docker compose exec db createdb -U meanwhile meanwhile_test
uv run pytest                    # DB tests use TEST_DATABASE_URL (defaults to that database)
uv run ruff check . && uv run ruff format --check .
uv run mypy
```

## Data

Events come from [Wikidata](https://www.wikidata.org/) (CC0). `data/events.jsonl` is a committed
snapshot, so the import and CI never need network access. To refresh it:

```sh
uv run python -m meanwhile fetch data/events.jsonl
```

The fetch takes the most-linked items of eleven event types (battles, treaties, earthquakes,
sieges, outbreaks and more), capped per type so battles don't crowd out the rest, and pages
through the Wikidata Query Service politely.

## Schema notes

Historical dates are the hard part, so the `events` table
([migration](src/meanwhile/migrations/001_create_events.sql)) stores them explicitly instead of
forcing them into a `date` column:

- **Astronomical years.** `start_year` is an integer where 0 is 1 BCE and -215 is 216 BCE.
  BCE dates sort and compare like any other number, and the UI adds the BCE/CE label.
- **Precision.** `start_precision` is one of millennium, century, decade, year, month, day
  (Wikidata codes 6 to 11). Month and day are `NULL` when finer than the precision, never a
  placeholder `01-01`. A check constraint forbids a day without a month.
- **Ranges.** An optional end date has its own precision. `earliest_year` and `latest_year`
  hold every year the event may touch, widened by precision ("1850, century" becomes 1800
  to 1899) and by the end date, so period searches compare two integers.
- **Calendar.** Wikidata records whether a date is Julian or Gregorian; it is kept as given,
  not converted.
- **Unknown stays unknown.** Location, country and region are nullable. Events without a place
  are kept and shown as "location unknown".
- **Idempotent import.** `wikidata_id` is unique, so the import can upsert on it.

Indexes are added together with the queries that need them, each checked with `EXPLAIN ANALYZE`.

Migrations are plain SQL files applied in order by `python -m meanwhile migrate`.

## License

Code: MIT, see [LICENSE](LICENSE). The data license will be stated separately once the dataset is chosen.
