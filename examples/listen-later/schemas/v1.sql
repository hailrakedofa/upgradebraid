CREATE TABLE episode (
    slug TEXT NOT NULL PRIMARY KEY,
    title TEXT NOT NULL,
    resume_ms INTEGER CHECK (resume_ms >= 0)
);
