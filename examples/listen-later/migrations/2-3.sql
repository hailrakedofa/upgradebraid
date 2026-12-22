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
SELECT slug, label FROM listen_item;

INSERT INTO playback(slug, started, position_ms)
SELECT slug, resume_ms IS NOT NULL, coalesce(resume_ms, 0) FROM listen_item;

DROP TABLE listen_item;
