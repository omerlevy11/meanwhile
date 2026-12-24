-- GET /map/events finds points inside a lon/lat box. A GiST index on the location as
-- geometry serves the box test (&&); see "Indexes" in the README for the numbers.
CREATE INDEX events_location_map_idx ON events USING gist ((location::geometry));
