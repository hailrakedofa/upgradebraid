CREATE TABLE last_success (
  source TEXT PRIMARY KEY NOT NULL REFERENCES sources(name),
  run_id INTEGER REFERENCES runs(run_id)
);
INSERT INTO last_success
SELECT s.name, (SELECT r.run_id FROM runs AS r WHERE r.source=s.name
    AND r.state='ok' AND r.finished_at IS NOT NULL
    ORDER BY r.finished_at DESC, r.run_id DESC LIMIT 1)
FROM sources AS s;
