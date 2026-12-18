CREATE EXTENSION IF NOT EXISTS postgis;

-- Wikidata precision codes 6..11. Coarser and finer values are not imported.
CREATE TYPE date_precision AS ENUM ('millennium', 'century', 'decade', 'year', 'month', 'day');

CREATE TYPE calendar_model AS ENUM ('gregorian', 'julian', 'unknown');

CREATE TABLE events (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Natural key from the source; the import upserts on it.
    wikidata_id     text NOT NULL UNIQUE CHECK (wikidata_id ~ '^Q[1-9][0-9]*$'),
    label           text NOT NULL,
    description     text,
    event_type      text NOT NULL,

    -- Years are astronomical: 0 = 1 BCE, -215 = 216 BCE.
    -- Parts finer than the precision are NULL, never placeholders.
    start_year      integer NOT NULL,
    start_month     smallint CHECK (start_month BETWEEN 1 AND 12),
    start_day       smallint CHECK (start_day BETWEEN 1 AND 31),
    start_precision date_precision NOT NULL,
    end_year        integer,
    end_month       smallint CHECK (end_month BETWEEN 1 AND 12),
    end_day         smallint CHECK (end_day BETWEEN 1 AND 31),
    end_precision   date_precision,
    calendar        calendar_model NOT NULL DEFAULT 'unknown',

    -- Every year the event may touch, widened by precision and end date.
    -- Period searches compare against these two columns only.
    earliest_year   integer NOT NULL,
    latest_year     integer NOT NULL,

    location        geography(Point, 4326),
    country         text,
    region          text,
    wikipedia_url   text,
    imported_at     timestamptz NOT NULL DEFAULT now(),

    CHECK (start_day IS NULL OR start_month IS NOT NULL),
    CHECK (end_day IS NULL OR end_month IS NOT NULL),
    CHECK ((end_year IS NULL) = (end_precision IS NULL)),
    CHECK (end_month IS NULL OR end_year IS NOT NULL),
    CHECK (earliest_year <= latest_year)
);
