CREATE TABLE sources (name TEXT PRIMARY KEY NOT NULL);
CREATE TABLE runs (
  run_id INTEGER PRIMARY KEY,
  source TEXT NOT NULL REFERENCES sources(name),
  state TEXT NOT NULL CHECK (state IN ('ok','error','pending')),
  finished_at INTEGER
);
