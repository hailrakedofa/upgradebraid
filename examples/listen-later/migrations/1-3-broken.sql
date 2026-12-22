-- INTENTIONAL regression: SQLite treats both 0 and NULL as false here.
CREATE TABLE catalog (
    slug TEXT NOT NULL PRIMARY KEY,
    label TEXT NOT NULL
);

CREATE TABLE playback (
    slug TEXT NOT NULL PRIMARY KEY REFERENCES catalog(slug),
    started INTEGER NOT NULL CHECK (started IN (0, 1)),
    position_ms INTEGER NOT NULL CHECK (position_ms >= 0)
);

INSERT INTO catalog(slug, label)
SELECT slug, title FROM episode;

INSERT INTO playback(slug, started, position_ms)
SELECT slug, CASE WHEN resume_ms THEN 1 ELSE 0 END, coalesce(resume_ms, 0) FROM episode;

DROP TABLE episode;
