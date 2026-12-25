-- Who led in an event, so a search for a person's name finds it (data/people.jsonl).
CREATE TABLE people (
    wikidata_id   text PRIMARY KEY CHECK (wikidata_id ~ '^Q[1-9][0-9]*$'),
    name          text NOT NULL,
    -- One per line. Kept as text, not an array, so searched_text can be generated from it.
    other_names   text NOT NULL DEFAULT '',
    sitelinks     integer NOT NULL DEFAULT 0 CHECK (sitelinks >= 0),
    searched_text text NOT NULL GENERATED ALWAYS AS (search_text(name || E'\n' || other_names)) STORED
);

CREATE TABLE event_people (
    event_id  text NOT NULL REFERENCES events (wikidata_id) ON DELETE CASCADE,
    person_id text NOT NULL REFERENCES people (wikidata_id) ON DELETE CASCADE,
    PRIMARY KEY (person_id, event_id)
);
