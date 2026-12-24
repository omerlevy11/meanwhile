-- Wikidata often lists several countries (modern and historical, e.g. Italy and
-- Ancient Rome) and several continents for one event, so keep them all as arrays
-- instead of forcing a single, possibly wrong, value.
ALTER TABLE events
    DROP COLUMN country,
    DROP COLUMN region,
    ADD COLUMN countries text[] NOT NULL DEFAULT '{}',
    ADD COLUMN regions   text[] NOT NULL DEFAULT '{}'
        CHECK (regions <@ ARRAY['Africa', 'Antarctica', 'Asia', 'Europe',
                                'North America', 'Oceania', 'South America']),
    -- Number of Wikipedia/Wikimedia pages about the event: a rough, source-provided
    -- notability signal used to rank results.
    ADD COLUMN sitelinks integer NOT NULL DEFAULT 0 CHECK (sitelinks >= 0),
    -- Some events have no English label; store that as unknown rather than a QID.
    ALTER COLUMN label DROP NOT NULL;
