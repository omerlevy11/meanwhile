# meanwhile

Explore historical events by place and period, and answer one question: what else was
happening in the world at that time?

**Try it: [meanwhile-lovat.vercel.app](https://meanwhile-lovat.vercel.app/)**

![The Meanwhile page for the Battle of Waterloo: a dark map with arcs from Belgium to events on other continents, and lists of those events by region](docs/meanwhile-page.png)

For example, in 1815, the year of Waterloo,
[Mount Tambora](https://en.wikipedia.org/wiki/1815_eruption_of_Mount_Tambora) erupted
in what is now Indonesia, the most powerful eruption in recorded history. And the
[Battle of New Orleans](https://en.wikipedia.org/wiki/Battle_of_New_Orleans) was fought
that January, after the treaty ending the war had already been signed (both details
from the linked Wikipedia articles). Ask
for `/?event=Q48314` and both show up next to Waterloo, with South American
independence battles (Maipú, Boyacá, Ayacucho) and the Black War in Tasmania.

The data is 13,311 events from [Wikidata](https://www.wikidata.org/): wars, battles, sieges,
treaties, revolutions, earthquakes, eruptions, epidemics and more, from prehistory to today. Dates are
never shown more precisely than the source gives them, and unknown names, dates and
places are shown as unknown.

## Three eras

Real results from the full import (`GET /events/{id}/meanwhile`, 10 years either side,
3 per region):

**Battle of Zama, 19 October 202 BCE** (Africa), [`/?event=Q200056`](https://meanwhile-lovat.vercel.app/?event=Q200056)
- Asia: Roman–Seleucid War (192 to 188 BCE), Syrian Wars (274 to 168 BCE), Battle of the Arius (208 BCE)
- Europe: Second Punic War (218 to 201 BCE), Macedonian Wars (214 to 148 BCE), Battle of Cynoscephalae (197 BCE)

**Siege of Baghdad, 29 January to 10 February 1258** (Asia), [`/?event=Q369560`](https://meanwhile-lovat.vercel.app/?event=Q369560)
- Africa: Seventh Crusade (1248 to 1254), Battle of Fariskur (6 April 1250), Battle of Salé (10 September 1260)
- Europe: Reconquista (722 to 1492), Livonian Crusade (1198 to the 1290s), Byzantine–Bulgarian Wars (680 to 1355)

**1883 eruption of Krakatoa** (Asia), [`/?event=Q8094772`](https://meanwhile-lovat.vercel.app/?event=Q8094772)
- Africa: First Boer War (1880 to 1881), Anglo-Zulu War (1879), Mahdist War (1881 to 1899)
- Europe: Berlin Conference (1884 to 1885), Berne Convention for the Protection of Literary and Artistic Works (9 September 1886), Treaty of San Stefano (3 March 1878)
- North America: Haymarket affair (4 May 1886), Wounded Knee Massacre (29 December 1890), Battle of the Little Bighorn (25 June 1876)
- Oceania: 1886 eruption of Mount Tarawera (10 June 1886), 1888 North Canterbury earthquake (1 September 1888), 1881 Castle Hill earthquake (5 December 1881)
- South America: War of the Pacific (1879 to 1884), Conquest of the Desert (1884), War of Canudos (1893 to 1897)

Older periods have fewer events with a known region, so ancient results are thinner.

![The map page for 1815, give or take 10 years: gold dots across Europe, the Americas, Africa and Asia, with a year slider](docs/map-page.png)

## Development

Requires Docker, or Python 3.12 with [uv](https://docs.astral.sh/uv/).

```sh
docker compose up --build        # API on http://localhost:8000, PostGIS on 5432
curl localhost:8000/health
docker compose exec app uv run --no-sync python -m meanwhile import data/events.jsonl \
  --people data/people.jsonl --connections data/connections.jsonl --causes data/causes.jsonl

uv sync                          # local tooling
docker compose up -d --wait db
docker compose exec db createdb -U meanwhile meanwhile_test
uv run pytest                    # DB tests use TEST_DATABASE_URL (defaults to that database)
uv run ruff check . && uv run ruff format --check .
uv run mypy
```

## Deployment

The app is set up for [Vercel](https://vercel.com/docs/frameworks/backend/fastapi) with a
[Neon](https://neon.com/) Postgres database (PostGIS included), both in Frankfurt
(`vercel.json`). It needs one environment variable, `DATABASE_URL`, which Neon's Vercel
integration sets. Each production build applies pending migrations and imports
`data/events.jsonl`, `data/people.jsonl`, `data/connections.jsonl` and `data/causes.jsonl` before
the new version goes live; preview builds leave the database alone.

## Meanwhile page

Open http://localhost:8000/ to search for an event and see what else was happening
elsewhere at the time, on a map and grouped by region. Suggestions appear as you type, from
the second letter; pick one with a click, a tap or the arrow keys and Enter. The country and year boxes narrow
the search, or list the most notable events there and then with no text at all; years may be
BCE (`500 BCE`). Link straight to one with
`/?event=Q48314` (Battle of Waterloo). With no event in the address the page opens on
Waterloo.

Each event opens with an explanation: the introduction of its English Wikipedia article, first
paragraph shown and the rest behind **Read more**. The visitor's browser loads it from Wikipedia
when the event is opened, so nothing is stored here and events added later get one too. The 1,187
events of the snapshot without an English article show Wikidata's short description, if there is one.

**How it connects** shows what the event was part of, what led to it, what it led to, the events
just before and after it in the same war or campaign, and the best known events in it. About half
of the events have connections; for the others the section is left out. A cause or a result taken from
Wikipedia comes with the sentence that states it and a link to the article.

`/map` shows every event with a known location in the chosen years, with a year slider
(801 BCE to 2025) and a "give or take" range. Click a dot for the event and its Meanwhile
link; share a view as `/map?year=1815&span=10`. The 500 most notable events in view are
drawn, and the page says when there are more.

**Save to study list**, under an event's name, adds it to the list at `/study`, where a quiz of up to
ten questions asks when the saved events were, what led to them and what they led to, then offers
the missed ones again. The list is kept in the browser's `localStorage`: there are no accounts, so it
doesn't follow you to another device, and on an iPhone the home screen app and Safari each have their own.

On an iPhone, Share > Add to Home Screen gives the site its own icon and opens it full screen,
like an app.

The pages are plain HTML and JavaScript (`src/meanwhile/static/`) that call the API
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
  - `q`: words in the event's names, or in the name of someone who led in it (`napoleon`
    finds Waterloo), in any order, ignoring case, accents and dash style
    (`maipu` finds Maipú). Alternative English names count too (`ww2` finds World War II).
    Every word must match, and may match inside a longer word, but events where they all
    match the start of a word come first, and before those, events where words of up to three
    letters match whole (`wwi` finds World War I before WWII). Events with no English name
    are found only by a year or the other filters.
    - People match by the start of a word in their name or other names, and can be combined
      with the rest: `napoleon waterloo`, `napoleon 1805`. `matched_people` lists who
      matched. Events of a person called exactly what was typed rank with event names that
      start with the words; those of namesakes come after. Mostly battles, sieges and wars
      have people; see "Data".
    - Years work too: `waterloo 1815`, `cannae 216 bce`, or just `1066`. A number without
      an era counts as a year when it has 3 or 4 digits, and may also be part of the name.
    - When nothing matches, words of 4 or 5 letters may have one letter wrong and longer
      ones two (`watreloo` finds Waterloo). Those results have `approximate: true`, come
      closest first, and are a single page.
  - `from_year`, `to_year`: events whose possible years overlap this period, so a
    "19th century" event (1801 to 1900) is found by any of those years. Either side
    may be left open.
  - `region`: one of Africa, Antarctica, Asia, Europe, North America, Oceania,
    South America. `country`: an exact country name as Wikidata labels it
    (e.g. `Ancient Rome`, `Italy`). Events with no known place never match these.
  - `limit` (1 to 100, default 20) and `offset`; `next_offset` is null on the last page.

- `GET /countries`: every name the `country` filter accepts, with its number of events,
  most first.

- `GET /events/{id}/meanwhile?years=10&per_region=6`: what else was happening at the
  time, elsewhere in the world. It compares the event's possible years, widened by
  `years` (0 to 100) on each side, and for every other region lists the `per_region`
  (1 to 10) most notable events that overlap that period and share no region with the
  event. Limits:
  - Regions come from the continents of an event's countries and locations on Wikidata, so they are coarse:
    Russia and Turkey count as both Europe and Asia. Sharing no region keeps Borodino
    out of Waterloo's "Asia", but also drops Manzikert (Anatolia) from Hastings'.
  - An event listed under several other regions can appear in each.
  - 1,160 events have no region (436 of them do have coordinates) and are left out,
    because we can't say where they happened.
  - An event in three or more regions with no single map location, such as World War II,
    has hardly any "elsewhere" left, so it is compared with every region, its own included.
  - A local event whose countries span many regions has few regions left to compare with,
    and the result can be empty: Gaugamela (Africa, Asia, Europe) can only get the others.
  - Long events (the Reconquista, 722 to 1492) overlap many periods and turn up often.

- `GET /events/{id}/connections?parts=8`: how the event is connected to others.
  - `part_of`: what it belongs to, the shortest first (Waterloo: the Hundred Days, then the
    Napoleonic Wars). `parts`: the `parts` (1 to 1,000) most notable events that belong directly
    to it, in order of time, out of `parts_total`.
  - `causes`, `results`: as Wikidata states them (about 170 for all events), and as Wikipedia does
    (`data/causes.jsonl`). Those from Wikipedia have a `quote`: the sentence (`text`), the `article`
    and its `url`; for the others it is null. An empty list doesn't mean there were none.
  - `before`, `after`: as Wikidata states them, about 190 for all events.
  - `neighbors`: the two closest events on each side, by start date, that belong to the same
    event (`within`). Only events whose dates put them clearly before or after count.
  - Events with no English name are left out.

- `GET /quiz?event=Q48314&event=Q361&limit=10`: multiple-choice questions about up to 100 events,
  different on every call. Each has a `prompt`, four `options` and the position of the right one
  (`answer`); every event is asked about once before any is asked about twice.
  - `date`: the year an event began, or its decade or century when no more is known. Skipped when
    the event's name contains it, or its description names an earlier year than the only one known.
    Dates of other events of the same name are never among the wrong options.
  - `cause`, `result`: one of the event's stated causes or results, with its `quote` if there is one.
    Only events with a known cause or result get these. The wrong options are ruled out by their
    dates: they began after the event, or before it for a result.
  - Events that aren't in the dataset or have no English name are left out, so `questions` can be empty.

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

Measured with `EXPLAIN ANALYZE`, PostgreSQL 18, on the v0.1 snapshot (11,113 events), or
the previous one (13,000 events) for text search. Times are of the query's top plan node,
with and without the index (`migrations/003`):

| Index | Serves | Example | Without | With |
|---|---|---|---|---|
| `(sitelinks DESC, wikidata_id)` | ranking; lets a broad search stop after one page | no filters | 9.7 ms | 0.1 ms |
| trigram GIN on `search_names(label, aliases)` (`migrations/007`) | `q` (`LIKE '%...%'`, which a btree can't serve) | `q=waterloo` | 37.4 ms | 3.5 ms |
| `(earliest_year, latest_year)` | narrow periods | 500 to 401 BCE (42 rows) | 2.1 ms | 0.3 ms |
| GIN on `countries` | rare countries | `country=Peru` (72 rows) | 3.7 ms | 0.4 ms |

A text search sorts everything it matches, so the broadest word is the slowest: `q=battle`
(4,547 rows) takes 31 ms. Looking for the closest names compares every name, with no index:
up to about 500 ms per request, only when nothing else matched.
A name also looks through every person, with no index: `q=napoleon` takes about 30 ms and
`q=alexander the great` about 120 ms.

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

Connections between the events have their own file, also from Wikidata. Refresh it after the events:

```sh
uv run python -m meanwhile fetch-connections data/events.jsonl data/connections.jsonl
```

It keeps Wikidata's statements that an event is part of, was caused by, or followed another one,
from either side, and guesses none. When a battle is part of a campaign that isn't in the data, it
is connected to the war that campaign was part of. Connections that the years contradict (a battle
after its war ended) or that are stated in both directions are dropped. The import replaces all
connections with the file's.

`data/causes.jsonl` adds causes that English Wikipedia states. A script collected the sentences with a
causal phrase ("led to", "in response to") and a link to another event of the snapshot from the
articles of the 1,000 or so best known events, in December 2026. Claude read each one and kept those
where the sentence itself says that one event led to the other, whether as a fact or as the view of
those it names. The sentence is stored with the link, so anyone can judge it. The file isn't generated
again by a command: to add a cause, add a line with the Wikidata IDs of the `cause` and the `effect`,
the `article` and the `quote`.

The fetch of the events first takes the most-linked items of eleven exact event types (battles, treaties,
earthquakes, sieges, outbreaks and more), capped per type so battles don't crowd out the rest.
Then it adds the major events (20 or more sitelinks) of broader types and all their subtypes:
wars, genocides, rebellions, attacks, disasters, treaties and so on. It pages through the Wikidata Query
Service politely, and finishes with every event's alternative English names.

Those rules miss some of the most famous events: eras such as the Renaissance, and events
Wikidata dates another way, such as Apollo 11 (launch date). So the fetch also takes a
short hand-picked list, `FAMOUS_EVENTS` in `fetch.py`; add a Wikidata ID there for another one.
Events with no date at all on Wikidata, such as the Trail of Tears, can't be added. A few items
with misleading dates are left out by `SKIPPED_ITEMS`.

The World Wars' countries are those where at least two of their battles or other parts took
place, because Wikidata itself lists almost none for them.

`python -m meanwhile import data/events.jsonl` applies migrations and then loads the snapshot in one
transaction, upserting on the Wikidata ID, so running it again updates rows instead of
duplicating them. Records whose date is coarser than a millennium, or that end before they start, are
skipped and counted. The
import only adds and updates: an event that drops out of a newer snapshot stays in the table.

`data/people.jsonl` lists who led in the events. Wikidata links few leaders to single battles
(Waterloo has neither Napoleon nor Wellington), so this reads which people the commander
fields of the events' English Wikipedia infoboxes link to, and takes their names, other names
and sitelinks from Wikidata. To refresh it after the events:

```sh
uv run python -m meanwhile fetch-people data/events.jsonl data/people.jsonl
```

Wikipedia limits how fast its API may be read, so this can take over an hour. Load it with
`python -m meanwhile import data/events.jsonl --people data/people.jsonl`, which replaces all
people. Commanders without a link or an article of their own are missing, and so are people who
took part without commanding.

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
- **Calendar.** Days before 15 October 1582 that Wikidata marks as Julian are stored in the
  Julian calendar, as history books give them (Hastings: 14 October 1066). The query service
  returns them converted to Gregorian, so the import converts them back. Later days are all
  Gregorian, so the October Revolution is on 7 November 1917 and the Gunpowder Plot on
  15 November 1605 (5 November in England's calendar then). `calendar` describes the start date.
- **Unknown stays unknown.** Location is nullable, and so is `label`: about 370 events have no
  English label on Wikidata, and the QID is not passed off as a name. `countries` and `regions`
  are arrays that can be empty: Wikidata often lists both a modern and a historical country
  (Italy and Ancient Rome), so all are kept rather than guessing one. Regions are the seven continents; composite labels
  such as "Eurasia" are dropped because they don't say which one. Events without a place are kept.
- **Notability.** `sitelinks` (how many Wikimedia pages cover the event) is kept to rank results.
- **Idempotent import.** `wikidata_id` is unique, so the import can upsert on it.

Indexes are added together with the queries that need them, each checked with `EXPLAIN ANALYZE`.

Migrations are plain SQL files applied in order by `python -m meanwhile migrate`.

## License and attribution

- Code: MIT, see [LICENSE](LICENSE).
- Event data: [Wikidata](https://www.wikidata.org/), released under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). The snapshot in
  `data/events.jsonl` is CC0 too. Each event links back to its Wikidata item, and to its
  English Wikipedia article where there is one.
- Explanations: introductions of [Wikipedia](https://en.wikipedia.org/) articles by their
  contributors, under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). They are
  shown with a link to the article and the license, and are not stored in this repository.
- Sentences quoted in `data/causes.jsonl`: from the [Wikipedia](https://en.wikipedia.org/) article named
  on each line, by its contributors, under
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), without their links and footnotes.
- People: names from Wikidata (CC0). Who commanded where was read from the infoboxes of
  [English Wikipedia](https://en.wikipedia.org/) articles, whose text is available under
  [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/); no article text is copied.
- Map data: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors,
  under the ODbL. The tiles are OpenStreetMap's standard tiles, served by the OpenStreetMap
  Foundation and shown with attribution on both pages.
- [Leaflet](https://leafletjs.com/) 1.9.4: BSD-2-Clause, bundled with its license in
  `src/meanwhile/static/vendor/leaflet/`.
- Fonts: Fraunces and Public Sans, loaded from Google Fonts (SIL Open Font License).
