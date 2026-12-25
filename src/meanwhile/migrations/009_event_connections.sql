-- How events are connected according to Wikidata (data/connections.jsonl):
-- from_event is a part of, a cause of, or came just before to_event.
CREATE TABLE event_connections (
    kind       text NOT NULL CHECK (kind IN ('part_of', 'cause', 'precedes')),
    from_event text NOT NULL REFERENCES events (wikidata_id) ON DELETE CASCADE,
    to_event   text NOT NULL REFERENCES events (wikidata_id) ON DELETE CASCADE,
    PRIMARY KEY (from_event, kind, to_event),
    CHECK (from_event <> to_event)
);

-- The other direction: the parts of a war, the causes of an event.
CREATE INDEX event_connections_to_idx ON event_connections (to_event, kind);
