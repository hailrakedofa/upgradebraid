CREATE TABLE last_success (
  source TEXT PRIMARY KEY NOT NULL REFERENCES sources(name),
  run_id INTEGER REFERENCES runs(run_id)
);
INSERT INTO last_success
SELECT s.name, MAX(r.run_id) FROM sources AS s
LEFT JOIN runs AS r ON r.source=s.name AND r.state='ok' AND r.finished_at IS NOT NULL
GROUP BY s.name;
