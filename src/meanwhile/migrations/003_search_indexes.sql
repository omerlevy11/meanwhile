-- Indexes for GET /events. Each was kept only after EXPLAIN ANALYZE on the full
-- snapshot (11,113 events) showed the planner using it and a clear speed-up;
-- see "Indexes" in the README for the numbers.

-- Results are ranked by notability. Walking this index lets an unfiltered or
-- broadly filtered search stop after one page instead of sorting every row.
CREATE INDEX events_rank_search_idx ON events (sitelinks DESC, wikidata_id);

-- Text search is a case-insensitive substring match (ILIKE '%...%'), which a
-- btree cannot serve. Trigrams can.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX events_label_search_idx ON events USING gin (label gin_trgm_ops);

-- Period filters test overlap: earliest_year <= to AND latest_year >= from.
CREATE INDEX events_period_search_idx ON events (earliest_year, latest_year);

-- Country filter: countries @> ARRAY[...].
CREATE INDEX events_countries_search_idx ON events USING gin (countries);
