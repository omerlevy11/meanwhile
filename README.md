# meanwhile

Explore historical events by place and period, and answer one question: what else was happening in the world at that time?

Work in progress. Setup, schema notes and dataset attribution will follow with v0.1.

## Development

Requires Docker, or Python 3.12 with [uv](https://docs.astral.sh/uv/).

```sh
docker compose up --build        # API on http://localhost:8000, PostGIS on 5432
curl localhost:8000/health
docker compose exec app uv run --no-sync python -m meanwhile import data/events.jsonl

uv sync                          # local tooling
docker compose up -d --wait db
docker compose exec db createdb -U meanwhile meanwhile_test
uv run pytest                    # DB tests use TEST_DATABASE_URL (defaults to that database)
uv run ruff check . && uv run ruff format --check .
uv run mypy
```

## Meanwhile page

Open http://localhost:8000/ to search for an event and see what else was happening
elsewhere at the time, on a map and grouped by region. Link straight to one with
`/?event=Q48314` (Battle of Waterloo). With no event in the address the page opens on
Waterloo.

`/map` shows every event with a known location in the chosen years, with a year slider
(801 BCE to 2025) and a "give or take" range. Click a dot for the event and its Meanwhile
link; share a view as `/map?year=1815&span=10`. The 500 most notable events in view are
drawn, and the page says when there are more.

Both pages are plain HTML and JavaScript (`src/meanwhile/static/`) that call the API
below, with shared styles in `site.css`. The map uses [Leaflet](https://leafletjs.com/) 1.9.4 (BSD-2-Clause,
bundled in `static/vendor/leaflet` with its license) and OpenStreetMap's standard tiles,
darkened in CSS. Visitors' browsers load the tiles from tile.openstreetmap.org and the
fonts (Fraunces, Public Sans) from Google Fonts.

## API

Years are astronomical, as in Wikidata: `0` is 1 BCE and `-215` is 216 BCE. Every
response also carries a readable `display` date.

- `GET /events/{id}`: one event by Wikidata ID, with its source links.
- `GET /events?q=&from_year=&to_year=&region=&country=&limit=&offset=`: events that
  match every given filter, most notable (most Wikipedia/Wikimedia sitelinks) first.
  - `q`: case-insensitive text in the event's name. Events with no English name are
    found only by the other filters.
  - `from_year`, `to_year`: events whose possible years overlap this period, so a
    "19th century" event (1801 to 1900) is found by any of those years. Either side
    may be left open.
  - `region`: one of Africa, Antarctica, Asia, Europe, North America, Oceania,
    South America. `country`: an exact country name as Wikidata labels it
    (e.g. `Ancient Rome`, `Italy`). Events with no known place never match these.
  - `limit` (1 to 100, default 20) and `offset`; `next_offset` is null on the last page.

- `GET /events/{id}/meanwhile?years=10&per_region=3`: what else was happening at the
  time, elsewhere in the world. It compares the event's possible years, widened by
  `years` (0 to 100) on each side, and for every other region lists the `per_region`
  (1 to 10) most notable events that overlap that period and share no region with the
  event. Limits:
  - Regions come from Wikidata's country to continent links, so they are coarse:
    Russia and Turkey count as both Europe and Asia. Sharing no region keeps Borodino
    out of Waterloo's "Asia", but also drops Manzikert (Anatolia) from Hastings'.
  - An event listed under several other regions can appear in each.
  - 1,864 events have no region (1,280 of them do have coordinates) and are left out,
    because we can't say where they happened.
  - An event that already spans many regions has few regions left to compare with, and
    the result can be empty: Gaugamela (Africa, Asia, Europe) gets no groups.

- `GET /map/events?west=&south=&east=&north=&from_year=&to_year=&limit=500`: events
  with a known location inside a map area and year range, as GeoJSON
  (`application/geo+json`), most notable first. Longitudes beyond ±180 wrap, so a map's
  raw viewport bounds can be sent as they are. A span of 360° or more means the whole
  world, and if, after wrapping, `east` is less than `west`, the area crosses the antimeridian. `truncated` is true when more matched than
  `limit` (1 to 2,000). Events with no known location are never on the map.

```sh
curl 'localhost:8000/events?q=siege&from_year=-499&to_year=-400&limit=3'
```

## Indexes

Measured with `EXPLAIN ANALYZE` on the full snapshot (11,113 events), PostgreSQL 18,
time of the query's top plan node with and without the index (`migrations/003`):

| Index | Serves | Example | Without | With |
|---|---|---|---|---|
| `(sitelinks DESC, wikidata_id)` | ranking; lets a broad search stop after one page | no filters | 9.7 ms | 0.1 ms |
| trigram GIN on `label` | `q` (`ILIKE '%...%'`, which a btree can't serve) | `q=waterloo` | 10.0 ms | 0.2 ms |
| `(earliest_year, latest_year)` | narrow periods | 500 to 401 BCE (42 rows) | 2.1 ms | 0.3 ms |
| GIN on `countries` | rare countries | `country=Peru` (72 rows) | 3.7 ms | 0.4 ms |

For common filters (a busy period, `Europe`, `Japan`) the planner walks the ranking
index and filters as it goes, which is faster than either filter index. `regions` has no
index: the rarest region takes 1.6 ms without one, so it isn't worth the upkeep yet.
`wikidata_id` lookups use the unique constraint's index (0.06 ms).

`GET /map/events` uses a GiST index on `location::geometry` (`migrations/004`). Its box
test compares plain longitude and latitude, so box edges follow the map's straight lines.
Times are for whole queries, limit 500:

| Area and years | Without | With | Plan with the index |
|---|---|---|---|
| Paris area, all years (112 rows) | 3.4 ms | 0.9 ms | GiST bitmap scan |
| Across the Pacific, 1800 to 1900 | 1.2 ms | 0.6 ms | GiST on both boxes, plus the period index |
| Whole world, all years | 13.7 ms | 1.1 ms | walks the ranking index, stops at 501 |
| Europe, 1700 to 1900 | 3.1 ms | 3.8 ms | walks the ranking index; the period index alone was slightly faster |

Meanwhile needs no new index. It reads the events overlapping the period through the
period index, then ranks them per region with a window function. Without the period
index the three test cases below took 3.3, 3.2 and 1.5 ms; with it they take 1.3, 2.4 and
0.2 ms. The cases are Waterloo ±10 years (496 candidates), San Francisco 1906 ±10 years
(539) and the Gaugamela case, 341 to 321 BCE
(26 candidates, all sharing a region with it, so the answer is empty). The region condition is a negated overlap
(`NOT regions && ...`), which a GIN index on `regions` can't serve.

## Data

Events come from [Wikidata](https://www.wikidata.org/) (CC0). `data/events.jsonl` is a committed
snapshot, so the import and CI never need network access. To refresh it:

```sh
uv run python -m meanwhile fetch data/events.jsonl
```

The fetch takes the most-linked items of eleven event types (battles, treaties, earthquakes,
sieges, outbreaks and more), capped per type so battles don't crowd out the rest, and pages
through the Wikidata Query Service politely.

`python -m meanwhile import data/events.jsonl` applies migrations and loads the snapshot in one
transaction, upserting on the Wikidata ID, so running it again updates rows instead of
duplicating them. Records whose date is coarser than a millennium are skipped and counted. The
import only adds and updates: an event that drops out of a newer snapshot stays in the table.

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
  hold every year the event may touch, widened by precision and by the end date, so period
  searches compare two integers. Coarse precisions follow Wikidata's own reading
  ([Help:Dates](https://www.wikidata.org/wiki/Help:Dates)): decades run 1880-1889, centuries
  and millennia are ordinal, so "1850, century" means the 19th century, 1801 to 1900. BCE
  periods mirror that (the 1st century BCE is 100 to 1 BCE).
- **Calendar.** Wikidata records whether a date is Julian or Gregorian; the start date's
  calendar is kept as given, not converted.
- **Unknown stays unknown.** Location is nullable, and so is `label`: about 370 events have no
  English label on Wikidata, and the QID is not passed off as a name. `countries` and `regions`
  are arrays that can be empty: Wikidata often lists both a modern and a historical country
  (Italy and Ancient Rome), so all are kept rather than guessing one. Regions are the seven continents; composite labels
  such as "Eurasia" are dropped because they don't say which one. Events without a place are kept.
- **Notability.** `sitelinks` (how many Wikimedia pages cover the event) is kept to rank results.
- **Idempotent import.** `wikidata_id` is unique, so the import can upsert on it.

Indexes are added together with the queries that need them, each checked with `EXPLAIN ANALYZE`.

Migrations are plain SQL files applied in order by `python -m meanwhile migrate`.

## License

Code: MIT, see [LICENSE](LICENSE). The data license will be stated separately once the dataset is chosen.
