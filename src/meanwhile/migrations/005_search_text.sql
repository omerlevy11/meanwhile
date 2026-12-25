-- Text search ignores case, accents and dash style, so "maipu" finds "Maipú" and
-- "heligoland-zanzibar" finds "Heligoland–Zanzibar".
CREATE EXTENSION IF NOT EXISTS unaccent;

-- An index needs an IMMUTABLE expression. unaccent() is only STABLE, because its
-- dictionary could be edited; we use the stock one and name it explicitly.
CREATE OR REPLACE FUNCTION search_text(value text) RETURNS text
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
    RETURN lower(public.unaccent('public.unaccent'::regdictionary, value));

-- Replaces the index on the plain label, which search no longer uses.
DROP INDEX events_label_search_idx;
CREATE INDEX events_label_search_idx ON events USING gin (search_text(label) gin_trgm_ops);
