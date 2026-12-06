-- A clause is rule text as cited at one ref. The same text can stand at more than one ref, as
-- when a rule is renumbered, so the text hash alone does not identify a citation.
ALTER TABLE clauses DROP CONSTRAINT clauses_pkey;
CREATE UNIQUE INDEX clauses_key ON clauses (text_hash, source, rule, coalesce(paragraph, 0));
CREATE INDEX clauses_hash ON clauses (text_hash);

-- Refs cited for text already stored under another ref were never recorded; recover them from
-- the citations, dated by the first run that cited each.
INSERT INTO clauses (text_hash, source, rule, paragraph, text, first_run_id, first_seen_at)
SELECT DISTINCT ON (cite->>'text_hash', cite->'ref')
  cite->>'text_hash', cite->'ref'->>'source', cite->'ref'->>'rule',
  (cite->'ref'->>'paragraph')::int, known.text, a.run_id, ru.opened_at
FROM requirement_audit a
JOIN runs ru ON ru.run_id = a.run_id
CROSS JOIN LATERAL jsonb_array_elements(a.clauses) cite
JOIN (SELECT DISTINCT ON (text_hash) text_hash, text FROM clauses) known
  ON known.text_hash = cite->>'text_hash'
ORDER BY cite->>'text_hash', cite->'ref', ru.opened_at, a.run_id
ON CONFLICT (text_hash, source, rule, coalesce(paragraph, 0)) DO NOTHING;
