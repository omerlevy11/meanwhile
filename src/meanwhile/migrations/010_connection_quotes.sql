-- The sentence of English Wikipedia that states a connection, and the title of its article
-- (data/causes.jsonl). Connections known only from Wikidata have neither.
ALTER TABLE event_connections
    ADD COLUMN quote         text,
    ADD COLUMN quote_article text,
    ADD CHECK ((quote IS NULL) = (quote_article IS NULL));
