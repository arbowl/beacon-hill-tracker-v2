-- The search column holds word stems, so a half-typed word can miss: 'housi' is not a prefix of
-- 'hous', the stem of 'housing'. Suggestions match prefixes of the words as written. Stored,
-- because a word found in most titles is matched by scanning, not from the index.
ALTER TABLE current_tenures ADD COLUMN title_words tsvector
  GENERATED ALWAYS AS (to_tsvector('simple', coalesce(title, ''))) STORED;
CREATE INDEX ct_title_words ON current_tenures USING gin (title_words);
