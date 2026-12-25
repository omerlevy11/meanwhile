-- levenshtein_less_equal(): how many letters apart two words are, for finding the
-- closest names when a search matches nothing. No index: it only runs in that case.
CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;
