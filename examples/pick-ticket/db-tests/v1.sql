CREATE TABLE pick (
    ticket_id TEXT NOT NULL,
    slot INTEGER NOT NULL CHECK (slot > 0),
    sku TEXT NOT NULL,
    note TEXT,
    PRIMARY KEY (ticket_id, slot)
) WITHOUT ROWID;
