-- Alternative English names from Wikidata, so "ww2" and "second world war" find World War II.
ALTER TABLE events ADD COLUMN aliases text[] NOT NULL DEFAULT '{}';

-- Every name of an event as one searchable text. array_to_string() is only STABLE because
-- some element types print differently per session; text elements don't, so this is safe
-- to index.
CREATE OR REPLACE FUNCTION search_names(label text, aliases text[]) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    RETURN search_text(concat_ws(E'\n', label, array_to_string(aliases, E'\n')));

-- Replaces the index on the label alone, which search no longer uses.
DROP INDEX events_label_search_idx;
CREATE INDEX events_names_search_idx ON events USING gin (search_names(label, aliases) gin_trgm_ops);
