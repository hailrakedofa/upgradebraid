CREATE TABLE listen_item (
    slug TEXT NOT NULL PRIMARY KEY,
    label TEXT NOT NULL,
    resume_ms INTEGER CHECK (resume_ms >= 0)
);
