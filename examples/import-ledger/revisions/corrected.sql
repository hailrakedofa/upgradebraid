CREATE TABLE last_success (
  source TEXT PRIMARY KEY NOT NULL REFERENCES sources(name),
  run_id INTEGER REFERENCES runs(run_id)
);
WITH ranked AS (
  SELECT source, run_id,
         ROW_NUMBER() OVER (PARTITION BY source ORDER BY finished_at DESC, run_id DESC) AS n
  FROM runs WHERE state='ok' AND finished_at IS NOT NULL
)
INSERT INTO last_success
SELECT s.name, r.run_id FROM sources AS s
LEFT JOIN ranked AS r ON r.source=s.name AND r.n=1;
