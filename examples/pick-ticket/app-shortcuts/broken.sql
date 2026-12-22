-- Intentionally wrong: reduces several legitimate slots to one row per SKU.
CREATE TABLE ticket (
    ticket_id TEXT NOT NULL PRIMARY KEY
) WITHOUT ROWID;

CREATE TABLE pick_line (
    ticket_id TEXT NOT NULL REFERENCES ticket(ticket_id),
    slot_no INTEGER NOT NULL CHECK (slot_no > 0),
    sku TEXT NOT NULL,
    note TEXT,
    PRIMARY KEY (ticket_id, slot_no)
) WITHOUT ROWID;

INSERT INTO ticket SELECT DISTINCT ticket_id FROM pick;
INSERT INTO pick_line(ticket_id, slot_no, sku, note)
SELECT p.ticket_id, p.slot, p.sku, p.note
FROM pick AS p
WHERE p.slot = (SELECT min(q.slot) FROM pick AS q
                WHERE q.ticket_id = p.ticket_id AND q.sku = p.sku);
DROP TABLE pick;
